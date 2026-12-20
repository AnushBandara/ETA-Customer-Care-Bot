"""The send handler (design §12.2 to §12.4, MSG-05, REL-01).

1. Name lookup if needed, outside any transaction (at most 2 s).
2. Under the lock: every gate, render, and commit `dispatching`. The job stays claimed.
3. The Send API call, outside any transaction.
4. Under the lock: apply the result and finish the job.

A reply that is no longer `queued` is never sent again, so a rerun after a crash between
steps 3 and 4 cannot send twice; the echo or the sweeper resolves it (design §12.5).
"""

import logging
import time
from dataclasses import dataclass

import httpx
from sqlalchemy import func, select, update

from app.budget.blockers import open_blocker, paused
from app.db.models.conversations import Conversation
from app.db.models.decisions import Decision, OutboundMessage
from app.db.models.jobs import Job
from app.db.models.messages import Message, MessageVersion
from app.db.session import transaction
from app.fbweb import client as fbweb_client
from app.fbweb import is_fbweb_page, uses_graph
from app.handoff.handoff import open_handoff
from app.jobs.claims import ClaimLost, complete, retry_later
from app.jobs.locks import conversation_lock
from app.jobs.tasks import HANDLERS, backoff
from app.messages.media import files_of
from app.messages.render import PLACEHOLDER
from app.meta import errors
from app.meta import graph as meta_graph
from app.meta.tokens import TokenKeyError
from app.sending.authorize import Dispatch, authorize
from app.sending.media_upload import UploadFailed, ensure, forget, save
from app.sending.profile import fetch_first_name
from app.sending.reconcile import hand_off, mark_sent, metadata
from app.telegram import client as tg_client
from app.telegram import errors as tg_errors
from app.telegram.parse import is_telegram_page

log = logging.getLogger(__name__)

LOCK_WAIT = 0.5
TEMPORARY_ATTEMPTS = 3  # code 1200 or no connection: at most 3 tries (design §12.4)
RATE_LIMIT_MIN_DELAY = 2.0
RATE_LIMIT_MAX_DELAY = 60.0
RATE_LIMIT = "rate_limit"
BLOCKERS = {errors.AUTH: "META_AUTH", errors.PERMISSION: "META_PERMISSION"}
TG_BLOCKERS = {errors.AUTH: "TG_AUTH", errors.PERMISSION: "TG_DISCONNECTED"}
WEB_BLOCKERS = {errors.AUTH: "WEB_LOGIN", errors.PERMISSION: "WEB_BROKEN"}
SHORT_WAIT = 5  # a later bubble waits once for a 429 this short (§32.6)
NEXT_PART = "fbweb_next_part"  # the job runs again for a browser reply's next bubble


@dataclass(frozen=True)
class Next:
    """What happens to the send job after the result is recorded."""

    action: str  # done or retry
    delay: float = 0.0
    err: str | None = None
    counts: bool = True


DONE = Next("done")
CONTINUE = Next("continue")  # the bubble went: send the next one
# Meta's answer to an unknown or expired attachment id, seen on the test Page (S25.1): code -1,
# subcode 2018012. Code 100 (invalid parameter) is treated the same, to be safe.
REFUSED_COPY_SUBCODE = 2018012
INVALID_PARAMETER = 100


def refused_copy(outcome: errors.Outcome) -> bool:
    if outcome.reason == tg_errors.FILE_REFUSED:
        return True
    return outcome.subcode == REFUSED_COPY_SUBCODE or outcome.code == INVALID_PARAMETER


def handle_send(job: Job) -> None:
    reply = _reply(job.ref_id)
    lookup_name_if_needed(reply)
    upload_failure = upload_files_if_needed(reply)
    with transaction() as session:
        if not conversation_lock(session, job.conversation_id):
            retry_later(session, job, LOCK_WAIT, counts=False)
            return
        outbound = session.get(OutboundMessage, job.ref_id, populate_existing=True)
        if _cut_short(outbound) and job.last_error == NEXT_PART:
            # A browser reply's next bubble (send_bubbles). Clear the mark first: a crash
            # while this bubble is typed must not send it twice.
            session.execute(update(Job).where(Job.id == job.id).values(last_error=None))
            conv = session.get(Conversation, outbound.conversation_id)
            ready, start = Dispatch(
                outbound.id, conv.page_id, conv.psid, outbound.rendered_text or "",
                outbound.quick_replies or [], metadata(outbound.id), outbound.parts,
            ), outbound.parts_sent  # fmt: skip
        elif _cut_short(outbound):
            # A rerun after a crash between bubbles: the next one may have gone. Never resend.
            outbound.error_detail = f"partial {outbound.parts_sent}/{len(outbound.parts)}"
            open_handoff(session, session.get(Conversation, outbound.conversation_id),
                         "SEND_UNCERTAIN")  # fmt: skip
            complete(session, job)
            return
        else:
            if upload_failure is not None and outbound.status == "queued":
                if upload_failure.kind == errors.RETRYABLE and job.attempts < TEMPORARY_ATTEMPTS:
                    retry_later(session, job, backoff(job.attempts), upload_failure.reason)
                    return
                # Out of tries: authorize still runs every gate first, so a newer turn or a
                # pause wins; a reply that would go out hands off there (a file has no copy).
                outbound.error_code = upload_failure.reason
            start = 0
            ready = authorize(session, outbound) if outbound.status == "queued" else None
            if ready is None:
                complete(session, job)  # ended by a gate, or already handled: never resend
                return
    # `dispatching` is committed: from here the send counts as possibly made (REL-01).
    if ready.parts is not None:
        send_bubbles(job, ready, start)
        return
    outcome, mid = send(ready)
    log.info("send outbound %s: %s", ready.outbound_id, outcome.reason)
    with transaction() as session:
        conversation_lock(session, job.conversation_id, wait=True)
        next_step = apply_result(session, job, ready.outbound_id, outcome, mid)
    finish_job(job, next_step)


HANDLERS["send"] = handle_send


def send(ready: Dispatch, part: int | None = None) -> tuple[errors.Outcome, str | None]:
    """Send the reply, or one bubble of a reply with files."""
    if is_telegram_page(ready.page_id):
        return send_telegram(ready, part)
    if is_fbweb_page(ready.page_id):
        return send_fbweb(ready, part)
    try:
        client = meta_graph.graph(ready.page_id)
    except TokenKeyError:  # the token cannot be read: an admin must fix the key (§26.2)
        return errors.Outcome(errors.AUTH, "token_key"), None
    except Exception as exc:  # the token could not be loaded; nothing was sent, so retry
        return errors.Outcome(errors.RETRYABLE, f"graph_setup:{type(exc).__name__}"), None
    try:
        if part is None:
            response = client.send_message(
                ready.psid, ready.text, ready.quick_replies, ready.metadata
            )
        else:
            bubble, last = ready.parts[part], part == len(ready.parts) - 1
            replies = ready.quick_replies if last else None  # buttons on the last bubble
            tag = metadata(ready.outbound_id, part)
            if bubble["type"] == "text":
                response = client.send_message(ready.psid, bubble["text"], replies, tag)
            else:
                response = client.send_attachment(
                    ready.psid, bubble["kind"], bubble["attachment_id"], replies, tag
                )
    except httpx.HTTPError as exc:
        return errors.classify(exc), None
    outcome = errors.classify(response)
    if outcome.kind != errors.OK:
        return outcome, None
    try:
        mid = response.json().get("message_id")
    except (ValueError, AttributeError):
        mid = None
    if not mid:  # accepted without an id: we cannot be sure it went out
        return errors.Outcome(errors.UNCERTAIN, "no_message_id"), None
    return outcome, mid


def send_telegram(ready: Dispatch, part: int | None) -> tuple[errors.Outcome, str | None]:
    """The same as send, through the customer bot (§32.6). A file sent without a saved
    file_id is uploaded, and the file_id Telegram gives back is saved for the next reply."""
    try:
        client = tg_client.client(ready.page_id)
    except tg_client.NotReady as exc:
        return exc.outcome, None
    except Exception as exc:  # the connection could not be read; nothing was sent
        return errors.Outcome(errors.RETRYABLE, f"telegram_setup:{type(exc).__name__}"), None
    field = bubble = None
    try:
        if part is None:
            response = client.send_message(ready.psid, ready.text, ready.quick_replies)
        else:
            bubble, last = ready.parts[part], part == len(ready.parts) - 1
            replies = ready.quick_replies if last else None
            if bubble["type"] == "text":
                response = client.send_message(ready.psid, bubble["text"], replies)
            else:
                response, field = client.send_file(
                    ready.psid, bubble["media_id"], bubble.get("attachment_id"), replies
                )
    except httpx.HTTPError as exc:
        return tg_errors.classify(exc), None
    except KeyError:  # the file is gone: nothing was sent
        return errors.Outcome(errors.PERMANENT, "media_missing"), None
    outcome = tg_errors.classify(response)
    if outcome.kind != errors.OK:
        return outcome, None
    mid = tg_client.message_id(response)
    if mid is None:
        return errors.Outcome(errors.UNCERTAIN, "no_message_id"), None
    if field is not None and bubble.get("attachment_id") is None:
        new_id = tg_client.file_id(response, field)
        try:
            if new_id:
                save(ready.page_id, bubble["media_id"], new_id)
        except Exception:  # the reply went out; the next one uploads the file again
            log.exception("saving file_id for media %s failed", bubble["media_id"])
    return outcome, mid


def send_fbweb(ready: Dispatch, part: int | None) -> tuple[errors.Outcome, str | None]:
    """The same as send, typed by the browser bridge (design §33). Buttons become a
    numbered list; files come from the bot, so there is no saved copy to refuse."""
    if part is None:
        return fbweb_client.send_text(
            ready.page_id, None, ready.psid, ready.text, ready.quick_replies
        )
    bubble, last = ready.parts[part], part == len(ready.parts) - 1
    replies = ready.quick_replies if last else None
    if bubble["type"] == "text":
        return fbweb_client.send_text(ready.page_id, None, ready.psid, bubble["text"], replies)
    return fbweb_client.send_file(
        ready.page_id, None, ready.psid, bubble["media_id"], bubble["kind"], replies
    )


def apply_result(session, job: Job, outbound_id: int, outcome: errors.Outcome, mid) -> Next:
    """Record the Send API result. Returns what to do with the job afterwards.

    The job is finished in a separate transaction (finish_job), so a claim that expired
    while waiting for the lock can never roll back a result Meta already gave.
    """
    outbound = session.get(OutboundMessage, outbound_id, populate_existing=True)
    if outcome.kind == errors.OK:
        if not mark_sent(session, outbound, mid) and outbound.status == "sent":
            outbound.meta_mid = outbound.meta_mid or mid  # the echo got here first
        return DONE
    # The sweeper may have marked a slow call `uncertain`; a definite answer still counts.
    if outbound.status not in ("dispatching", "uncertain"):
        return DONE  # an echo already confirmed it, or staff took over meanwhile
    outbound.error_code = outcome.reason
    outbound.error_detail = _detail(outcome)
    if outcome.kind == errors.UNCERTAIN:
        outbound.status = "uncertain"  # an echo confirms it, or staff take over (§12.5)
        return DONE
    if outcome.kind == errors.RETRYABLE:
        if outcome.reason == RATE_LIMIT:
            outbound.status = "queued"
            delay = max(_rate_limit_delay(session, outbound), outcome.retry_after or 0)
            return Next("retry", delay, RATE_LIMIT, counts=False)
        if job.attempts < TEMPORARY_ATTEMPTS:
            outbound.status = "queued"
            return Next("retry", backoff(job.attempts), outcome.reason)
    outbound.status = "failed"
    if outcome.kind in BLOCKERS:  # a bad token or permission pauses that Page
        page_id = session.get(Conversation, outbound.conversation_id).page_id
        kinds = (
            TG_BLOCKERS if is_telegram_page(page_id)
            else WEB_BLOCKERS if is_fbweb_page(page_id)
            else BLOCKERS
        )  # fmt: skip
        open_blocker(session, kinds[outcome.kind], f"Send API: {_detail(outcome)}", page_id=page_id)
    reason = "STALE_MESSAGE" if outcome.reason == "outside_window" else "SEND_FAILED"
    hand_off(session, outbound, reason)
    return DONE


def send_bubbles(job: Job, ready: Dispatch, start: int = 0) -> None:
    """Send a reply's bubbles in order (§27.4). Each result is recorded under the lock
    before the next bubble; the first bubble that fails or is unknown ends the reply. On a
    browser Page each bubble may take 40 s, so each gets its own run of the job (S30.10)."""
    for part in range(start, len(ready.parts)):
        outcome, mid = send(ready, part)
        if (
            part
            and outcome.reason == RATE_LIMIT
            and (outcome.retry_after or SHORT_WAIT + 1) <= SHORT_WAIT
        ):
            time.sleep(outcome.retry_after)  # Telegram said how long: wait once (§32.6)
            outcome, mid = send(ready, part)
        log.info("send outbound %s part %s: %s", ready.outbound_id, part, outcome.reason)
        with transaction() as session:
            conversation_lock(session, job.conversation_id, wait=True)
            if part == 0:
                next_step = apply_first_bubble(session, job, ready, outcome, mid)
            else:
                next_step = apply_later_bubble(session, ready, part, outcome, mid)
        if next_step is not CONTINUE:
            finish_job(job, next_step)
            return
        if is_fbweb_page(ready.page_id) and part + 1 < len(ready.parts):
            finish_job(job, Next("retry", 0, NEXT_PART, counts=False))
            return
    finish_job(job, DONE)


def apply_first_bubble(session, job: Job, ready: Dispatch, outcome: errors.Outcome, mid) -> Next:
    outbound = session.get(OutboundMessage, ready.outbound_id, populate_existing=True)
    bubble = ready.parts[0]
    if (
        outcome.kind == errors.PERMANENT
        and refused_copy(outcome)
        and bubble["type"] == "file"
        and outbound.status in ("dispatching", "uncertain")
        and job.attempts < TEMPORARY_ATTEMPTS
    ):
        # Nothing went out and Meta refused its saved copy: upload again, then retry once.
        forget(session, ready.page_id, bubble["media_id"])
        outbound.status, outbound.parts = "queued", None
        return Next("retry", backoff(job.attempts), "attachment_refused")
    next_step = apply_result(session, job, ready.outbound_id, outcome, mid)
    if outbound.status == "sent":
        # Sent, by this answer or by its echo arriving first (then even a timeout here is
        # known to have gone out): the next bubble may follow.
        outbound.part_mids, outbound.parts_sent = [mid or outbound.meta_mid], 1
        return CONTINUE
    return next_step


def apply_later_bubble(session, ready: Dispatch, part: int, outcome: errors.Outcome, mid) -> Next:
    outbound = session.get(OutboundMessage, ready.outbound_id, populate_existing=True)
    if outcome.kind == errors.OK:
        outbound.part_mids, outbound.parts_sent = [*outbound.part_mids, mid], part + 1
        return CONTINUE
    bubble = ready.parts[part]
    if refused_copy(outcome) and bubble["type"] == "file":
        forget(session, ready.page_id, bubble["media_id"])  # the next reply uploads it again
    # The reply is already sent in part. ponytail: no retry of a later bubble, even a
    # definite throttle; staff finish the answer. Retry the bubble if this shows up often.
    outbound.error_code = outcome.reason
    outbound.error_detail = f"partial {part}/{len(ready.parts)} {_detail(outcome)}"
    reason = "SEND_UNCERTAIN" if outcome.kind == errors.UNCERTAIN else "SEND_FAILED"
    open_handoff(session, session.get(Conversation, outbound.conversation_id), reason)
    return DONE


def _cut_short(outbound: OutboundMessage) -> bool:
    return (
        outbound.status == "sent"
        and bool(outbound.parts)
        and (outbound.parts_sent < len(outbound.parts))
    )


def upload_files_if_needed(row) -> errors.Outcome | None:
    """Make sure the reply's files have a saved copy at Meta, outside any transaction
    (§27.3). Skipped when the reply cannot go out anyway (staff own the chat, or the Page
    is paused), so nothing is uploaded for it. Returns the failure, or None."""
    if row is None or row.status != "queued" or row.ownership != "bot":
        return None
    files = files_of((row.variants or {}).get(row.language))
    if not files:
        return None
    with transaction() as session:
        if paused(session, row.page_id) is not None:
            return None
    try:
        ensure(row.page_id, files)
    except UploadFailed as failed:
        return failed.outcome
    return None


def finish_job(job: Job, next_step: Next) -> None:
    try:
        with transaction() as session:
            if next_step.action == "retry":
                retry_later(session, job, next_step.delay, next_step.err, counts=next_step.counts)
            else:
                complete(session, job)
    except ClaimLost:
        # Another worker owns the job now. It finds the reply no longer queued and stops; a
        # retry that was due is picked up by the orphan sweep (design §12.5).
        log.warning("send job %s: claim lost after the result was recorded", job.id)


def _rate_limit_delay(session, outbound: OutboundMessage) -> float:
    """Throttling waits longer the longer it lasts: half the time since the decision,
    between 2 s and 60 s. It is not a failure, so it uses no attempt; the reply deadline
    ends it (design §12.4)."""
    created = session.scalar(select(Decision.created_at).where(Decision.id == outbound.decision_id))
    waited = (session.scalar(select(func.now())) - created).total_seconds()
    return min(max(RATE_LIMIT_MIN_DELAY, waited / 2), RATE_LIMIT_MAX_DELAY)


def _detail(outcome: errors.Outcome) -> str:
    return f"{outcome.reason} code={outcome.code} subcode={outcome.subcode}"


def _reply(outbound_id: int):
    """What the steps before authorization need, read once (no lock held)."""
    with transaction() as session:
        return session.execute(
            select(
                Conversation.id,
                Conversation.page_id,
                Conversation.psid,
                Conversation.first_name_at,
                Conversation.ownership,
                OutboundMessage.status,
                OutboundMessage.language,
                MessageVersion.variants,
            )  # fmt: skip
            .join(Conversation, Conversation.id == OutboundMessage.conversation_id)
            .join(Message, Message.id == OutboundMessage.message_id)
            .join(MessageVersion, MessageVersion.id == Message.current_version_id)
            .where(OutboundMessage.id == outbound_id)
        ).one_or_none()


def lookup_name_if_needed(row) -> None:
    """If the reply uses {first_name} and the name was never looked up, try once now."""
    if row is None or row.status != "queued" or row.first_name_at is not None:
        return
    if not uses_graph(row.page_id):
        return  # Telegram and the browser give the name with each message; there is no lookup
    text = ((row.variants or {}).get(row.language) or {}).get("text") or ""
    if PLACEHOLDER in text:
        fetch_first_name(row.id, row.page_id, row.psid)
