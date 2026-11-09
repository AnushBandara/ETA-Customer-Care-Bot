"""Per-conversation lock (design §8.5, QUE-02)."""

from sqlalchemy import text
from sqlalchemy.orm import Session

# Two-integer advisory lock keys, so conversation locks never collide with other locks.
LOCK_NAMESPACE = 7301


def conversation_lock(session: Session, conversation_id: int, wait: bool = False) -> bool:
    """Lock the conversation until the session's transaction ends.

    Without wait, never waits: returns False if another transaction holds it, and the caller
    uses retry_later(0.5). wait=True is for staff actions that cannot retry later; take it
    before touching any row, so it cannot deadlock. Never hold it across a network call.
    """
    params = {"ns": LOCK_NAMESPACE, "cid": conversation_id}
    if wait:
        session.execute(text("SELECT pg_advisory_xact_lock(:ns, :cid)"), params)
        return True
    return session.execute(text("SELECT pg_try_advisory_xact_lock(:ns, :cid)"), params).scalar()


def holds_conversation_lock(session: Session, conversation_id: int) -> bool:
    """True if this session's transaction holds the conversation lock."""
    return session.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted"
            " AND pid = pg_backend_pid() AND objsubid = 2"
            " AND classid::bigint = :ns AND objid::bigint = :cid)"
        ),
        {"ns": LOCK_NAMESPACE, "cid": conversation_id},
    ).scalar()
