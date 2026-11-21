"""The send handler (design §12.2 to §12.4, MSG-05, REL-01).

1. Name lookup if needed, outside any transaction (at most 2 s).
2. Under the lock: every gate, render, and commit `dispatching`. The job stays claimed.
3. The Send API call, outside any transaction.
4. Under the lock: apply the result and finish the job.

A reply that is no longer `queued` is never sent again, so a rerun after a crash between
steps 3 and 4 cannot send twice; the echo or the sweeper resolves it (design §12.5).
"""

import logging
from dataclasses import dataclass

import httpx
from sqlalchemy import func, select

from app.budget.blockers import open_blocker
from app.db.models.conversations import Conversation
from app.db.models.decisions import Decision, OutboundMessage
from app.db.models.jobs import Job
from app.db.models.messages import Message, MessageVersion
from app.db.session import transaction
from app.jobs.claims import ClaimLost, complete, retry_later
from app.jobs.locks import conversation_lock
from app.jobs.tasks import HANDLERS, backoff
from app.messages.render import PLACEHOLDER
from app.meta import errors
from app.meta import graph as meta_graph
from app.meta.tokens import TokenKeyError
from app.sending.authorize import Dispatch, authorize
from app.sending.profile import fetch_first_name
from app.sending.reconcile import hand_off, mark_sent

log = logging.getLogger(__name__)

LOCK_WAIT = 0.5
TEMPORARY_ATTEMPTS = 3  # code 1200 or no connection: at most 3 tries (design §12.4)
RATE_LIMIT_MIN_DELAY = 2.0
RATE_LIMIT_MAX_DELAY = 60.0
RATE_LIMIT = "rate_limit"
BLOCKERS = {errors.AUTH: "META_AUTH", errors.PERMISSION: "META_PERMISSION"}


@dataclass(frozen=True)
class Next:
    """What happens to the send job after the result is recorded."""

    action: str  # done or retry
    delay: float = 0.0
    err: str | None = None
    counts: bool = True


DONE = Next("done")


def handle_send(job: Job) -> None:
    lookup_name_if_needed(job.ref_id)
    with transaction() as session:
        if not conversation_lock(session, job.conversation_id):
            retry_later(session, job, LOCK_WAIT, counts=False)
            return
        outbound = session.get(OutboundMessage, job.ref_id, populate_existing=True)
        ready = authorize(session, outbound) if outbound.status == "queued" else None
        if ready is None:
            complete(session, job)  # ended by a gate, or already handled: never resend
            return
    # `dispatching` is committed: from here the send counts as possibly made (REL-01).
    outcome, mid = send(ready)
    log.info("send outbound %s: %s", ready.outbound_id, outcome.reason)
    with transaction() as session:
        conversation_lock(session, job.conversation_id, wait=True)
        next_step = apply_result(session, job, ready.outbound_id, outcome, mid)
    finish_job(job, next_step)


HANDLERS["send"] = handle_send


def send(ready: Dispatch) -> tuple[errors.Outcome, str | None]:
    try:
        client = meta_graph.graph(ready.page_id)
    except TokenKeyError:  # the token cannot be read: an admin must fix the key (§26.2)
        return errors.Outcome(errors.AUTH, "token_key"), None
    except Exception as exc:  # the token could not be loaded; nothing was sent, so retry
        return errors.Outcome(errors.RETRYABLE, f"graph_setup:{type(exc).__name__}"), None
    try:
        response = client.send_message(ready.psid, ready.text, ready.quick_replies, ready.metadata)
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
            return Next("retry", _rate_limit_delay(session, outbound), RATE_LIMIT, counts=False)
        if job.attempts < TEMPORARY_ATTEMPTS:
            outbound.status = "queued"
            return Next("retry", backoff(job.attempts), outcome.reason)
    outbound.status = "failed"
    if outcome.kind in BLOCKERS:  # a bad token or permission pauses that Page
        page_id = session.get(Conversation, outbound.conversation_id).page_id
        open_blocker(
            session, BLOCKERS[outcome.kind], f"Send API: {_detail(outcome)}", page_id=page_id
        )
    reason = "STALE_MESSAGE" if outcome.reason == "outside_window" else "SEND_FAILED"
    hand_off(session, outbound, reason)
    return DONE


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


def lookup_name_if_needed(outbound_id: int) -> None:
    """If the reply uses {first_name} and the name was never looked up, try once now."""
    with transaction() as session:
        row = session.execute(
            select(
                Conversation.id,
                Conversation.page_id,
                Conversation.psid,
                Conversation.first_name_at,
                OutboundMessage.status,
                OutboundMessage.language,
                MessageVersion.variants,
            )
            .join(Conversation, Conversation.id == OutboundMessage.conversation_id)
            .join(Message, Message.id == OutboundMessage.message_id)
            .join(MessageVersion, MessageVersion.id == Message.current_version_id)
            .where(OutboundMessage.id == outbound_id)
        ).one_or_none()
    if row is None or row.status != "queued" or row.first_name_at is not None:
        return
    text = ((row.variants or {}).get(row.language) or {}).get("text") or ""
    if PLACEHOLDER in text:
        fetch_first_name(row.id, row.page_id, row.psid)
