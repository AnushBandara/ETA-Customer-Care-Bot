"""The review queue for sent replies (design §14, REV-01, REV-02).

A review item is created in the transaction that records a send, so review can never delay
or block a reply. The customer never sees any of it.
"""

import secrets

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models.conversations import Conversation
from app.db.models.decisions import OutboundMessage, ReviewItem
from app.db.models.system import AuditLog
from app.db.settings import get_int_setting, get_setting
from app.handoff.handoff import open_handoff
from app.jobs.locks import conversation_lock

VERDICTS = ("correct", "wrong_message", "wrong_language", "should_handoff", "name_problem")
DEFAULT_SAMPLE_PERCENT = 20


class ReviewError(ValueError):
    pass


def create_for(session: Session, outbound: OutboundMessage) -> bool:
    """Queue a sent reply for review: every reply, or a sample when review_mode is `sample`.

    Returns True if an item was created. Any setting other than `sample` means all.
    """
    if get_setting(session, "review_mode", "all") == "sample":
        percent = get_int_setting(session, "review_sample_percent", DEFAULT_SAMPLE_PERCENT)
        if secrets.randbelow(100) >= percent:
            return False
    created = session.scalar(
        insert(ReviewItem)
        .values(outbound_id=outbound.id)
        .on_conflict_do_nothing(index_elements=["outbound_id"])
        .returning(ReviewItem.id)
    )
    return created is not None


def record_verdict(
    session: Session, review_id: int, verdict: str, user_id: int, note: str | None = None
) -> None:
    """Mark a review done. A verdict can be changed later; each change is audited."""
    if verdict not in VERDICTS:
        raise ReviewError(f"unknown verdict {verdict!r}")
    item = session.get(ReviewItem, review_id, with_for_update=True)
    if item is None:
        raise ReviewError(f"no review item {review_id}")
    item.status, item.verdict = "done", verdict
    item.note = (note or "").strip() or None
    item.reviewer_id, item.reviewed_at = user_id, session.scalar(select(func.now()))
    _audit(session, user_id, "review_verdict", review_id, {"verdict": verdict})


def handoff_from_review(session: Session, review_id: int, user_id: int) -> int:
    """Hand the conversation of a reply judged wrong to staff (REVIEW_FLAGGED).

    Takes the conversation lock (waiting) before changing anything, so it never races a
    decide or send handler. Returns the handoff id.
    """
    conversation_id = session.scalar(
        select(OutboundMessage.conversation_id)
        .join(ReviewItem, ReviewItem.outbound_id == OutboundMessage.id)
        .where(ReviewItem.id == review_id)
    )
    if conversation_id is None:
        raise ReviewError(f"no review item {review_id}")
    conversation_lock(session, conversation_id, wait=True)
    # Read the verdict only now, locked, so a change to `correct` meanwhile is seen.
    item = session.get(ReviewItem, review_id, with_for_update=True, populate_existing=True)
    if item.verdict in (None, "correct"):
        raise ReviewError("only a reply judged wrong can be handed to staff from review")
    conv = session.get(Conversation, conversation_id, populate_existing=True)
    handoff_id = open_handoff(session, conv, "REVIEW_FLAGGED")
    _audit(session, user_id, "review_handoff", review_id, {"handoff_id": handoff_id})
    return handoff_id


def _audit(session: Session, user_id: int, action: str, review_id: int, details: dict) -> None:
    session.add(
        AuditLog(
            actor_id=user_id,
            action=action,
            target_type="review_item",
            target_id=str(review_id),
            details=details,
        )
    )
