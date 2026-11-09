"""Automation blockers (design §6.6, §15.6, BUD-05, BUD-06).

Automation runs only while no blocker is active. S11 adds the admin side (pause, resume,
and cancelling queued replies when a blocker opens).
"""

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models.budget import AutomationBlocker

# Blockers about money hand off as BUDGET_PAUSED; the rest as MANUAL_PAUSE.
BUDGET_BLOCKERS = frozenset({"NO_CAP", "BUDGET", "LEDGER_DRIFT"})


def active_blocker(session: Session) -> str | None:
    """The kind of the oldest active blocker, or None when automation may run."""
    return session.scalar(
        select(AutomationBlocker.kind)
        .where(AutomationBlocker.resolved_at.is_(None))
        .order_by(AutomationBlocker.started_at)
        .limit(1)
    )


def pause_reason(kind: str) -> str:
    """The handoff reason for turns that a blocker of this kind stops."""
    return "BUDGET_PAUSED" if kind in BUDGET_BLOCKERS else "MANUAL_PAUSE"


def open_blocker(session: Session, kind: str, details: str) -> None:
    """Open a blocker, unless one of this kind is already active."""
    session.execute(
        insert(AutomationBlocker)
        .values(kind=kind, details=details)
        # Literal predicate: a bound one fails once psycopg prepares the statement (S4).
        .on_conflict_do_nothing(index_elements=["kind"], index_where=text("resolved_at IS NULL"))
    )
