"""Automation blockers (design §6.6, §15.6, §26.6, BUD-05, BUD-06, BUD-08).

A blocker stops one Page (page_id set) or every Page (page_id null). A Page's automation runs
only while no blocker for it or for every Page is active and its budget is not full. Opening
one queues a `blocker_handoff` job that hands off the queued replies it covers. Intake,
labels, review, and the dashboard keep working. Resolving one never touches handoffs: resume
applies to new turns only.
"""

import logging

from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.budget.periods import current_period, full, headroom
from app.db.models.budget import AutomationBlocker
from app.db.models.conversations import Conversation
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
# For one Page, these resolve only while its period has budget left (plan S11.5).
NEEDS_HEADROOM = frozenset({"BUDGET", "MANUAL_PAUSE"})
# Blockers that always belong to one Page (§26.6). The rest may cover every Page.
PAGE_ONLY = frozenset({
    "NO_CAP", "META_AUTH", "META_PERMISSION", "TG_AUTH", "TG_DISCONNECTED", "WEB_LOGIN",
    "WEB_BROKEN",
})  # fmt: skip
ACTIVE = AutomationBlocker.resolved_at.is_(None)


class CannotResolve(Exception):
    """The blocker must stay. The message tells the admin what to do first."""


def covers(page_id: str):
    """The condition for blockers that stop this Page: its own and those for every Page."""
    return or_(AutomationBlocker.page_id.is_(None), AutomationBlocker.page_id == page_id)


def active_blockers(session: Session, page_id: str | None = None) -> list[AutomationBlocker]:
    """Active blockers, oldest first: every one, or those that stop one Page."""
    query = select(AutomationBlocker).where(ACTIVE)
    if page_id is not None:
        query = query.where(covers(page_id))
    return list(session.scalars(query.order_by(AutomationBlocker.started_at, AutomationBlocker.id)))


def active_blocker(session: Session, page_id: str) -> str | None:
    """The kind of the oldest blocker that stops this Page, or None when it may run."""
    return session.scalar(
        select(AutomationBlocker.kind)
        .where(ACTIVE, covers(page_id))
        .order_by(AutomationBlocker.started_at, AutomationBlocker.id)
        .limit(1)
    )


def pause_reason(kind: str) -> str:
    """The handoff reason for turns that a blocker of this kind stops."""
    return "BUDGET_PAUSED" if kind in BUDGET_BLOCKERS else "MANUAL_PAUSE"


def paused(session: Session, page_id: str) -> str | None:
    """The handoff reason if this Page's automation must stop now, else None. Checked by
    decide and again just before each send (BUD-05)."""
    if (kind := active_blocker(session, page_id)) is not None:
        return pause_reason(kind)
    if full(current_period(session, page_id)):
        return "BUDGET_PAUSED"  # spend plus reservations reached the cap (BUD-05)
    return None


def open_blocker(
    session: Session, kind: str, details: str, user_id: int | None = None,
    page_id: str | None = None,
) -> bool:  # fmt: skip
    """Open a blocker for one Page, or for every Page when page_id is None, unless one of
    this kind and scope is already active. Returns True if opened.

    A new blocker also queues the job that hands off queued replies (design §15.6).
    """
    if kind in PAGE_ONLY and page_id is None:
        raise ValueError(f"{kind} belongs to one Page")
    blocker_id = session.execute(
        insert(AutomationBlocker)
        .values(kind=kind, details=details, page_id=page_id)
        # Literal predicate: a bound one fails once psycopg prepares the statement (S4).
        .on_conflict_do_nothing(
            index_elements=["kind", text("coalesce(page_id, '')")],
            index_where=text("resolved_at IS NULL"),
        )
        .returning(AutomationBlocker.id)
    ).scalar()
    if blocker_id is None:
        return False
    log.warning("automation blocker %s opened for page %s", kind, page_id or "all")
    _audit(session, user_id, "blocker_open", blocker_id, kind, page_id)
    job_id = create_job(
        session, "blocker_handoff", "maintenance", f"blocker_handoff:{blocker_id}",
        ref_id=blocker_id,
    )  # fmt: skip
    publish_after_commit(session, job_id, "maintenance")
    return True


def resolve_blocker(session: Session, kind: str, user_id: int, page_id: str | None = None) -> bool:
    """Resolve the active blocker of this kind and scope (one Page, or every Page when
    page_id is None). Returns False if none is active.

    For one Page, raises CannotResolve when NO_CAP has no cap yet, or BUDGET or MANUAL_PAUSE
    has no budget left this month (BUD-06). A blocker for every Page needs no headroom: each
    Page's own budget still gates it. Handoffs and cancelled replies stay as they are.
    """
    # The period lock comes first, as in admission and set_cap, so the two never deadlock.
    period = current_period(session, page_id, lock=True) if page_id is not None else None
    scope = (
        AutomationBlocker.page_id.is_(None)
        if page_id is None
        else AutomationBlocker.page_id == page_id
    )
    blocker = session.scalars(
        select(AutomationBlocker)
        .where(AutomationBlocker.kind == kind, ACTIVE, scope)
        .with_for_update()
    ).one_or_none()
    if blocker is None:
        return False
    if period is not None and kind == "NO_CAP" and period.cap_micro <= 0:
        raise CannotResolve("Set a monthly cap above 0 first.")
    if period is not None and kind in NEEDS_HEADROOM and headroom(period) <= 0:
        raise CannotResolve("No budget left this month. Raise the cap or reconcile first.")
    if kind == "TG_DISCONNECTED":
        from app.telegram.connections import connected  # it opens blockers: imported late

        if not connected(session, page_id):
            raise CannotResolve(
                "The Telegram account has not turned the bot back on with the right to reply. "
                "If it did, approve it again on Pages under Telegram accounts waiting, then resume."
            )
    if kind in ("WEB_LOGIN", "WEB_BROKEN"):
        from app.db.models.pages import Page
        from app.fbweb.commands import bridge_ready  # it opens blockers: imported late

        if not bridge_ready(session, session.get(Page, page_id)):
            raise CannotResolve(
                "The Facebook browser has not reported in, logged in and working, in the last "
                "2 minutes. Fix the browser first, then resume."
            )
    blocker.resolved_at = session.scalar(select(func.now()))
    blocker.resolved_by = user_id
    _audit(session, user_id, "blocker_resolve", blocker.id, kind, page_id)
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
        query = (
            select(OutboundMessage.id, OutboundMessage.conversation_id)
            .join(Decision, Decision.id == OutboundMessage.decision_id)
            .where(
                OutboundMessage.status.in_(UNSENT),
                Decision.created_at <= blocker.started_at,
            )
            .order_by(OutboundMessage.id)
        )
        if blocker.page_id is not None:  # only that Page's replies
            query = query.join(
                Conversation, Conversation.id == OutboundMessage.conversation_id
            ).where(Conversation.page_id == blocker.page_id)
        queued = session.execute(query).all()
    for outbound_id, conversation_id in queued:
        with transaction() as session:
            conversation_lock(session, conversation_id, wait=True)
            outbound = session.get(OutboundMessage, outbound_id, populate_existing=True)
            if outbound.status in UNSENT:
                hand_off(session, outbound, reason)
    with transaction() as session:
        complete(session, job)


HANDLERS["blocker_handoff"] = handle_blocker_handoff


def _audit(session: Session, user_id: int | None, action: str, blocker_id: int, kind: str,
           page_id: str | None):  # fmt: skip
    session.add(
        AuditLog(
            actor_id=user_id,
            action=action,
            target_type="automation_blocker",
            target_id=str(blocker_id),
            details={"kind": kind, "page": page_id},
        )
    )
