"""Save webhook events and queue their work (design §7.3, MSG-02, MSG-03, MSG-04).

Each event runs in its own transaction under the conversation lock, so a new event can never
commit between a handler's gates and its action (design §12.2).
"""

import logging
from datetime import datetime, timedelta

from psycopg.errors import LockNotAvailable
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.orm import Session

from app.db.models.conversations import Conversation, Event
from app.db.session import transaction
from app.db.settings import get_int_setting
from app.handoff.handoff import open_handoff
from app.jobs.claims import create_job
from app.jobs.locks import conversation_lock
from app.jobs.tasks import publish_after_commit
from app.meta.parse import NormalizedEvent
from app.sending.reconcile import reconcile_echo
from app.telegram.parse import is_telegram_page

log = logging.getLogger(__name__)

DEFAULT_DEBOUNCE_MS = 1500
# How long an event waits for a busy conversation before Meta is asked to retry.
LOCK_TIMEOUT = "5s"


def ingest_batch(events: list[NormalizedEvent]) -> bool:
    """Ingest each event in its own transaction. False means "retry later" (webhook 503).

    Only temporary problems ask Meta to retry: a busy conversation, or a database that is down
    or out of connections (MSG-02). A database outage stops the batch at once. An event that
    fails for any other reason would fail on every retry, so it is logged and skipped;
    otherwise Meta would retry the batch until it disabled the webhook. Logs keep only the
    error type, because messages can contain customer text.
    """
    ok = True
    for ev in events:
        try:
            with transaction() as session:
                ingest_event(session, ev)
        except OperationalError as exc:
            if isinstance(exc.orig, LockNotAvailable):
                log.warning("ingest: conversation busy, Meta will retry the batch")
                ok = False
                continue
            log.warning("ingest stopped, database unavailable: %s", type(exc.orig).__name__)
            return False
        except PoolTimeout:
            log.warning("ingest stopped, no free database connection")
            return False
        except Exception as exc:
            log.error("ingest skipped an event that cannot be saved: %s", type(exc).__name__)
    return ok


def ingest_event(session: Session, ev: NormalizedEvent) -> list[int]:
    """Save one event. Returns the ids of new jobs, published after commit. [] if duplicate."""
    # Handlers hold the lock only briefly. A long wait means something is stuck: fail the
    # event, so Meta retries it, instead of holding the webhook open.
    session.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
    conv_id = _conversation_id(session, ev.page_id, ev.psid)
    conversation_lock(session, conv_id, wait=True)
    conv = session.get(Conversation, conv_id, with_for_update=True, populate_existing=True)

    # Late: older than the customer's newest turn. Saved, never replied to (MSG-03). Echoes do
    # not count: a message that crossed with our reply is still the customer's newest turn.
    late = conv.last_inbound_at is not None and ev.meta_ts < conv.last_inbound_at
    actionable = ev.actionable and not late

    event_id = session.scalar(
        insert(Event)
        .values(
            page_id=ev.page_id,
            source_key=ev.source_key,
            conversation_id=conv_id,
            kind=ev.kind,
            direction=ev.direction,
            meta_ts=ev.meta_ts,
            text=ev.text,
            attachment_types=ev.attachment_types,
            payload=ev.payload,
            app_id=ev.app_id,
            mid=ev.mid,
            echo_metadata=ev.echo_metadata,
            actionable=actionable,
            revision=conv.revision + 1 if actionable else None,
        )
        .on_conflict_do_nothing(index_elements=["page_id", "source_key"])
        .returning(Event.id)
    )
    if event_id is None:
        return []  # duplicate delivery; already accepted

    if ev.referral is not None:
        if conv.first_referral is None:
            conv.first_referral = ev.referral
        last = conv.last_referral
        if last is None or ev.meta_ts >= datetime.fromisoformat(last["at"]):
            conv.last_referral = ev.referral

    if ev.first_name:  # Telegram sends the name with each message: no profile lookup (§32.5)
        conv.first_name, conv.first_name_at = ev.first_name, func.now()
    if ev.kind == "echo_staff":
        open_handoff(session, conv, "STAFF_TAKEOVER")
    if ev.kind == "echo_bot" and ev.echo_metadata:
        reconcile_echo(session, conv, ev.echo_metadata, ev.mid)  # confirms our send (§12.5)

    if not actionable:
        return []
    conv.revision += 1
    if ev.kind == "attachment":
        conv.pending_attachment = True
    conv.last_inbound_at = ev.meta_ts  # every actionable kind is customer-originated

    debounce = get_int_setting(session, "debounce_ms", DEFAULT_DEBOUNCE_MS)
    due = func.now() + timedelta(milliseconds=debounce)
    # The decide job is due after the debounce, so it is published with the same delay: a
    # worker that gets a job early finds it not due and drops it, leaving it to the sweep.
    jobs = [
        (create_job(session, "decide", "inbound", f"decide:{event_id}", conv_id, event_id, due),
         "inbound", debounce / 1000),
    ]  # fmt: skip
    if conv.first_name_at is None and not is_telegram_page(ev.page_id):
        profile = create_job(session, "profile_fetch", "profile", f"profile:{conv_id}", conv_id)
        jobs.append((profile, "profile", 0))
    new = [(job_id, queue, delay) for job_id, queue, delay in jobs if job_id is not None]
    for job_id, queue, delay in new:
        publish_after_commit(session, job_id, queue, delay)
    return [job_id for job_id, _, _ in new]


def _conversation_id(session: Session, page_id: str, psid: str) -> int:
    # DO NOTHING, so an existing row is not locked before the advisory lock is taken.
    session.execute(
        insert(Conversation)
        .values(page_id=page_id, psid=psid)
        .on_conflict_do_nothing(index_elements=["page_id", "psid"])
    )
    return session.scalar(
        select(Conversation.id).where(Conversation.page_id == page_id, Conversation.psid == psid)
    )
