"""Automation blockers (design §6.6, §15.6, BUD-05, BUD-06).

Automation runs only while no blocker is active and the budget is not full. Opening one
queues a `blocker_handoff` job that hands off every queued reply. Intake, labels, review,
and the dashboard keep working. Resolving one never touches handoffs: resume applies to
new turns only.
"""

import logging

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.budget.periods import current_period, full, headroom
from app.db.models.budget import AutomationBlocker
from app.db.models.decisions import Decision, OutboundMessage
from app.db.models.jobs import Job
from app.db.models.system import AuditLog
from app.db.session import transaction
from app.jobs.claims import complete, create_job
from app.jobs.locks import conversation_lock
from app.jobs.tasks import HANDLERS, publish_after_commit
from app.messages.versions import UNSENT
from app.sending.reconcile import hand_off

log = logging.getLogger(__name__)

# Blockers about money hand off as BUDGET_PAUSED; the rest as MANUAL_PAUSE.
BUDGET_BLOCKERS = frozenset({"NO_CAP", "BUDGET", "LEDGER_DRIFT"})
# These resolve only while the current period has budget left (plan S11.5).
NEEDS_HEADROOM = frozenset({"BUDGET", "MANUAL_PAUSE"})


class CannotResolve(Exception):
    """The blocker must stay. The message tells the admin what to do first."""


def active_blockers(session: Session) -> list[AutomationBlocker]:
    """Active blockers, oldest first."""
    return list(
        session.scalars(
            select(AutomationBlocker)
            .where(AutomationBlocker.resolved_at.is_(None))
            .order_by(AutomationBlocker.started_at, AutomationBlocker.id)
        )
    )


def active_blocker(session: Session) -> str | None:
    """The kind of the oldest active blocker, or None when automation may run."""
    return session.scalar(
        select(AutomationBlocker.kind)
        .where(AutomationBlocker.resolved_at.is_(None))
        .order_by(AutomationBlocker.started_at, AutomationBlocker.id)
        .limit(1)
    )


def pause_reason(kind: str) -> str:
    """The handoff reason for turns that a blocker of this kind stops."""
    return "BUDGET_PAUSED" if kind in BUDGET_BLOCKERS else "MANUAL_PAUSE"


def paused(session: Session) -> str | None:
    """The handoff reason if automation must stop now, else None. Checked by decide and
    again just before each send (BUD-05)."""
    if (kind := active_blocker(session)) is not None:
        return pause_reason(kind)
    if full(current_period(session)):
        return "BUDGET_PAUSED"  # spend plus reservations reached the cap (BUD-05)
    return None


def open_blocker(session: Session, kind: str, details: str, user_id: int | None = None) -> bool:
    """Open a blocker, unless one of this kind is already active. Returns True if opened.

    A new blocker also queues the job that hands off queued replies (design §15.6).
    """
    blocker_id = session.execute(
        insert(AutomationBlocker)
        .values(kind=kind, details=details)
        # Literal predicate: a bound one fails once psycopg prepares the statement (S4).
        .on_conflict_do_nothing(index_elements=["kind"], index_where=text("resolved_at IS NULL"))
        .returning(AutomationBlocker.id)
    ).scalar()
    if blocker_id is None:
        return False
    log.warning("automation blocker %s opened", kind)
    _audit(session, user_id, "blocker_open", blocker_id, kind)
    job_id = create_job(
        session, "blocker_handoff", "maintenance", f"blocker_handoff:{blocker_id}",
        ref_id=blocker_id,
    )  # fmt: skip
    publish_after_commit(session, job_id, "maintenance")
    return True


def resolve_blocker(session: Session, kind: str, user_id: int) -> bool:
    """Resolve the active blocker of this kind. Returns False if none is active.

    Raises CannotResolve when NO_CAP has no cap yet, or BUDGET or MANUAL_PAUSE has no budget
    left this month (BUD-06). Handoffs and cancelled replies stay as they are.
    """
    # The period lock comes first, as in admission and set_cap, so the two never deadlock.
    period = current_period(session, lock=True)
    blocker = session.scalars(
        select(AutomationBlocker)
        .where(AutomationBlocker.kind == kind, AutomationBlocker.resolved_at.is_(None))
        .with_for_update()
    ).one_or_none()
    if blocker is None:
        return False
    if kind == "NO_CAP" and period.cap_micro <= 0:
        raise CannotResolve("Set a monthly cap above 0 first.")
    if kind in NEEDS_HEADROOM and headroom(period) <= 0:
        raise CannotResolve("No budget left this month. Raise the cap or reconcile first.")
    blocker.resolved_at = session.scalar(select(func.now()))
    blocker.resolved_by = user_id
    _audit(session, user_id, "blocker_resolve", blocker.id, kind)
    return True


def handle_blocker_handoff(job: Job) -> None:
    """Hand off every reply prepared before the blocker opened and not sent yet (design
    §15.6, BUD-05), even if an admin resumed meanwhile: resume is for new turns only.

    One transaction per conversation, under its lock. The send gate also checks blockers,
    so a reply this job has not reached yet still goes to staff instead of Meta.
    """
    with transaction() as session:
        blocker = session.get(AutomationBlocker, job.ref_id)
        reason = pause_reason(blocker.kind)
        queued = session.execute(
            select(OutboundMessage.id, OutboundMessage.conversation_id)
            .join(Decision, Decision.id == OutboundMessage.decision_id)
            .where(
                OutboundMessage.status.in_(UNSENT),
                Decision.created_at <= blocker.started_at,
            )
            .order_by(OutboundMessage.id)
        ).all()
    for outbound_id, conversation_id in queued:
        with transaction() as session:
            conversation_lock(session, conversation_id, wait=True)
            outbound = session.get(OutboundMessage, outbound_id, populate_existing=True)
            if outbound.status in UNSENT:
                hand_off(session, outbound, reason)
    with transaction() as session:
        complete(session, job)


HANDLERS["blocker_handoff"] = handle_blocker_handoff


def _audit(session: Session, user_id: int | None, action: str, blocker_id: int, kind: str):
    session.add(
        AuditLog(
            actor_id=user_id,
            action=action,
            target_type="automation_blocker",
            target_id=str(blocker_id),
            details={"kind": kind},
        )
    )
