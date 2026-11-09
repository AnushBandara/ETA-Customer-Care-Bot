"""Save webhook events and queue their work (design §7.3, MSG-02, MSG-03, MSG-04).

Each event runs in its own transaction under the conversation lock, so a new event can never
commit between a handler's gates and its action (design §12.2).
"""

import logging
from datetime import timedelta

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.models.conversations import Conversation, Event
from app.db.models.system import Setting
from app.db.session import transaction
from app.handoff.handoff import open_handoff
from app.jobs.claims import create_job
from app.jobs.locks import conversation_lock
from app.jobs.tasks import publish_after_commit
from app.meta.parse import NormalizedEvent

log = logging.getLogger(__name__)

DEFAULT_DEBOUNCE_MS = 1500


def ingest_batch(events: list[NormalizedEvent]) -> bool:
    """Ingest each event in its own transaction. False if any failed (Meta then retries).

    Stops early when the database is unreachable, so a batch does not wait on every event.
    """
    ok = True
    for ev in events:
        try:
            with transaction() as session:
                ingest_event(session, ev)
        except OperationalError as exc:
            log.warning("ingest stopped, database unavailable: %s", type(exc).__name__)
            return False
        except Exception as exc:
            # Type only: messages can contain customer text.
            log.warning("ingest failed for one event: %s", type(exc).__name__)
            ok = False
    return ok


def ingest_event(session: Session, ev: NormalizedEvent) -> list[int]:
    """Save one event. Returns the ids of new jobs, published after commit. [] if duplicate."""
    conv_id = _conversation_id(session, ev.page_id, ev.psid)
    # Handlers hold the lock only briefly. A long wait means something is stuck: fail the
    # event, so Meta retries it, instead of holding the webhook open.
    session.execute(text("SET LOCAL lock_timeout = '5s'"))
    conversation_lock(session, conv_id, wait=True)
    conv = session.get(Conversation, conv_id, with_for_update=True, populate_existing=True)

    newest = session.scalar(select(func.max(Event.meta_ts)).where(Event.conversation_id == conv_id))
    late = newest is not None and ev.meta_ts < newest  # recorded, never replied to (MSG-03)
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
        if not late:
            conv.last_referral = ev.referral

    if ev.kind == "echo_staff":
        open_handoff(session, conv, "STAFF_TAKEOVER")
    # echo_bot is stored only. Reconciling uncertain sends is S9 (design §12.5).

    if not actionable:
        return []
    conv.revision += 1
    if ev.kind == "attachment":
        conv.pending_attachment = True
    conv.last_inbound_at = ev.meta_ts  # every actionable kind is customer-originated

    due = func.now() + timedelta(milliseconds=_debounce_ms(session))
    jobs = [
        (create_job(session, "decide", "inbound", f"decide:{event_id}", conv_id, event_id, due),
         "inbound"),
    ]  # fmt: skip
    if conv.first_name_at is None:
        profile = create_job(session, "profile_fetch", "profile", f"profile:{conv_id}", conv_id)
        jobs.append((profile, "profile"))
    new = [(job_id, queue) for job_id, queue in jobs if job_id is not None]
    for job_id, queue in new:
        publish_after_commit(session, job_id, queue)
    return [job_id for job_id, _ in new]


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


def _debounce_ms(session: Session) -> int:
    value = session.scalar(select(Setting.value).where(Setting.key == "debounce_ms"))
    return DEFAULT_DEBOUNCE_MS if value is None else int(value)
