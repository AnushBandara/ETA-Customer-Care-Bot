"""Per-conversation lock (design §8.5, QUE-02)."""

from sqlalchemy import text
from sqlalchemy.orm import Session

# Two-integer advisory lock keys, so conversation locks never collide with other locks.
LOCK_NAMESPACE = 7301


def conversation_lock(session: Session, conversation_id: int) -> bool:
    """Try to lock the conversation until the session's transaction ends. Never waits.

    Returns False if another transaction holds it; the caller then uses retry_later(0.5).
    Never hold it across a network call.
    """
    return session.execute(
        text("SELECT pg_try_advisory_xact_lock(:ns, :cid)"),
        {"ns": LOCK_NAMESPACE, "cid": conversation_id},
    ).scalar()
