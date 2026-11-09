"""Outbound end states, echo matching, and the uncertain-send sweep (design §12.4, §12.5).

A reply that may have reached Meta is never sent again. It becomes `sent` on a confirmed
response or a matching echo; otherwise staff take over (REL-01).
"""

import logging
from datetime import timedelta

from sqlalchemy import exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models.conversations import Conversation
from app.db.models.decisions import Decision, OutboundMessage
from app.db.models.handoffs import Milestone
from app.db.models.jobs import Job
from app.db.models.messages import MessageVersion
from app.db.session import transaction
from app.db.settings import reply_deadline
from app.handoff.handoff import open_handoff
from app.handoff.labels import set_label
from app.jobs.celery_app import app
from app.jobs.locks import conversation_lock
from app.review.review import create_for

log = logging.getLogger(__name__)

LINK_SENT = "LINK_SENT"
METADATA_PREFIX = "ob:"
DISPATCH_GRACE = timedelta(seconds=60)  # dispatching longer than this: the worker died
ECHO_GRACE = timedelta(seconds=120)  # uncertain longer than this: staff take over
ORPHAN_MARGIN = timedelta(seconds=60)  # past the reply deadline with no live send job


def metadata(outbound_id: int) -> str:
    return f"{METADATA_PREFIX}{outbound_id}"


def mark_sent(session: Session, outbound: OutboundMessage, mid: str | None) -> bool:
    """Record a confirmed send. Returns False if it was already recorded or never sent.

    The one place both a Send API response and an echo confirm a send, so the review item
    (REV-01) and the LINK_SENT label and milestone are added here, in the same transaction.
    """
    if outbound.status not in ("dispatching", "uncertain"):
        return False
    now = session.scalar(select(func.now()))
    outbound.status, outbound.accepted_at = "sent", now
    outbound.meta_mid = outbound.meta_mid or mid
    conv = session.get(Conversation, outbound.conversation_id)
    conv.last_bot_message_id, conv.last_bot_sent_at = outbound.message_id, now
    session.get(Decision, outbound.decision_id).status = "sent"
    create_for(session, outbound)
    version = session.get(MessageVersion, outbound.message_version_id or 0)
    if version is not None and version.link_message:
        set_label(session, conv.id, LINK_SENT, True)
        session.execute(
            insert(Milestone)
            .values(conversation_id=conv.id, kind=LINK_SENT, evidence=f"outbound:{outbound.id}")
            .on_conflict_do_nothing(index_elements=["conversation_id", "kind"])
        )  # counted once per contact (LBL-02)
    return True


def hand_off(session: Session, outbound: OutboundMessage, reason: str) -> None:
    """Give the conversation to staff because of this reply. The caller holds the lock.

    open_handoff cancels the reply if it is still queued.
    """
    conv = session.get(Conversation, outbound.conversation_id)
    open_handoff(session, conv, reason)
    decision = session.get(Decision, outbound.decision_id)
    decision.status, decision.handoff_reason = "handed_off", reason


def reconcile_echo(session: Session, conv: Conversation, echo_metadata: str, mid: str | None):
    """A bot echo carrying `ob:<id>` confirms that send (called by ingest under the lock)."""
    if not echo_metadata.startswith(METADATA_PREFIX):
        return
    try:
        outbound_id = int(echo_metadata.removeprefix(METADATA_PREFIX))
    except ValueError:
        return
    outbound = session.get(OutboundMessage, outbound_id)
    if outbound is not None and outbound.conversation_id == conv.id:
        mark_sent(session, outbound, mid)


@app.task(ignore_result=True)
def resolve_dispatching_sends() -> dict[str, int]:
    """Every 30 s (design §8.6): stuck dispatches become uncertain; uncertain sends with no
    echo, and queued replies whose send job died, go to staff."""
    with transaction() as session:
        stuck = session.execute(
            update(OutboundMessage)
            .where(
                OutboundMessage.status == "dispatching",
                OutboundMessage.dispatched_at < func.now() - DISPATCH_GRACE,
            )
            .values(status="uncertain", error_code="worker_lost")
        ).rowcount
        uncertain = session.execute(
            select(OutboundMessage.id, OutboundMessage.conversation_id)
            .join(Decision, Decision.id == OutboundMessage.decision_id)
            .where(
                OutboundMessage.status == "uncertain",
                OutboundMessage.dispatched_at < func.now() - ECHO_GRACE,
                Decision.status != "handed_off",
            )
        ).all()
        deadline = reply_deadline(session)
        live_job = exists().where(
            Job.kind == "send",
            Job.ref_id == OutboundMessage.id,
            Job.status.in_(("pending", "claimed")),
        )
        orphans = session.execute(
            select(OutboundMessage.id, OutboundMessage.conversation_id)
            .join(Decision, Decision.id == OutboundMessage.decision_id)
            .where(
                OutboundMessage.status == "queued",
                Decision.created_at < func.now() - deadline - ORPHAN_MARGIN,
                ~live_job,
            )
        ).all()
    for outbound_id, conversation_id in uncertain:
        _hand_off_once(outbound_id, conversation_id, "uncertain", "SEND_UNCERTAIN")
    for outbound_id, conversation_id in orphans:
        _hand_off_once(outbound_id, conversation_id, "queued", "SEND_FAILED")
    counts = {"stuck": stuck, "uncertain": len(uncertain), "orphans": len(orphans)}
    if any(counts.values()):
        log.warning("resolve_dispatching_sends: %s", counts)
    return counts


def _hand_off_once(outbound_id: int, conversation_id: int, status: str, reason: str) -> None:
    with transaction() as session:
        conversation_lock(session, conversation_id, wait=True)
        outbound = session.get(OutboundMessage, outbound_id, populate_existing=True)
        if outbound.status == status:  # an echo or a send may have resolved it meanwhile
            if status == "queued":
                outbound.status, outbound.error_code = "failed", "send_job_lost"
            hand_off(session, outbound, reason)
