"""Spend and controls: the BUD-02 values, cap, pause and resume, blockers, reconciliation
(requirements §7, BUD-01 to BUD-07). Everyone sees it; only admins change it."""

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select

from app.alerts.health import DEFAULT_NEAR_CAP
from app.budget import ledger, reconcile
from app.budget.blockers import (
    BUDGET_BLOCKERS,
    CannotResolve,
    active_blockers,
    open_blocker,
    resolve_blocker,
)
from app.budget.periods import current_period, full, spent
from app.config import get_settings
from app.dashboard.auth import Admin, Rep, Staff
from app.dashboard.common import page, parse_usd
from app.db.models.budget import AutomationBlocker, CapChange, ModelAttempt, Reconciliation
from app.db.models.users import User
from app.db.session import transaction
from app.db.settings import get_int_setting, get_setting

MAX_NOTE = 500
HISTORY = 20
# What an admin does about each blocker (design §15.6).
BLOCKER_HELP = {
    "NO_CAP": "Set a monthly cap above $0.",
    "MANUAL_PAUSE": "An admin paused automation. Resume when ready.",
    "BUDGET": "The cap was reached or lowered, or the Gateway refused for budget. Raise the cap "
    "or wait for the next month, then resolve.",
    "LEDGER_DRIFT": "The Gateway total and the local ledger disagree. Check the Vercel "
    "dashboard and the uncertain calls, then resolve.",
    "META_AUTH": "Meta refused the Page token. Replace it (runbook), then resolve.",
    "META_PERMISSION": "A Meta permission is missing. Fix it, run Sync labels, then resolve.",
    "RESTORED": "The database was restored. Finish the reconciliation checklist, then resolve.",
}
OPERATIONAL = frozenset({"META_AUTH", "META_PERMISSION", "RESTORED"})

router = APIRouter()


def automation_state(kinds: set[str], is_full: bool) -> str:
    """BUD-02: running, paused by staff, paused for budget, or blocked by an issue."""
    states = []
    if "MANUAL_PAUSE" in kinds:
        states.append("Paused by staff")
    if kinds & BUDGET_BLOCKERS or is_full:
        states.append("Paused for budget")
    if kinds & OPERATIONAL:
        states.append("Blocked by an operational issue")
    return ", ".join(states) or "Running"


def spend_view(session) -> dict:
    period = current_period(session)
    live = (ModelAttempt.period_id == period.id, ModelAttempt.purpose == "live")
    by_source = dict(
        session.execute(
            select(ModelAttempt.cost_source, func.coalesce(func.sum(ModelAttempt.cost_micro), 0))
            .where(*live, ModelAttempt.state == "settled")
            .group_by(ModelAttempt.cost_source)
        ).all()
    )
    blockers = active_blockers(session)
    kinds = {b.kind for b in blockers}
    used = spent(period) + period.reserved_micro
    near = get_int_setting(session, "near_cap_warning_percent", DEFAULT_NEAR_CAP)
    tz = get_settings().tz_display
    day = func.date(func.timezone(tz, ModelAttempt.dispatched_at))
    by_day = session.execute(
        select(
            day.label("day"),
            ModelAttempt.model,
            ModelAttempt.outcome,
            func.count().label("calls"),
            func.coalesce(func.sum(ModelAttempt.cost_micro), 0).label("cost"),
            func.bool_or(ModelAttempt.cost_source == "estimated").label("estimated"),
            func.count().filter(ModelAttempt.state.in_(("uncertain", "reserved"))).label("open"),
        )
        .where(*live)
        .group_by(day, ModelAttempt.model, ModelAttempt.outcome)
        .order_by(day.desc(), ModelAttempt.model, ModelAttempt.outcome)
    ).all()
    uncertain = session.scalars(
        select(ModelAttempt)
        .where(*live, ModelAttempt.state == "uncertain")
        .order_by(ModelAttempt.id)
    ).all()
    reconciliations = session.execute(
        select(Reconciliation, User.name)
        .outerjoin(User, User.id == Reconciliation.actor_id)
        .where(Reconciliation.period_id == period.id)
        .order_by(Reconciliation.id.desc())
        .limit(HISTORY)
    ).all()
    cap_changes = session.execute(
        select(CapChange, User.name)
        .join(User, User.id == CapChange.actor_id)
        .order_by(CapChange.id.desc())
        .limit(HISTORY)
    ).all()
    return {
        "period": period,
        "confirmed": by_source.get("confirmed", 0),
        "estimated": by_source.get("estimated", 0),
        "pending": period.reserved_micro,
        "available": max(0, period.cap_micro - used),
        "used_percent": (100 * used / period.cap_micro) if period.cap_micro else None,
        "near": near,
        "state": automation_state(kinds, full(period)),
        "blockers": blockers,
        "help": BLOCKER_HELP,
        "by_day": by_day,
        "uncertain": uncertain,
        "reconciliations": reconciliations,
        "cap_changes": cap_changes,
        "review_mode": get_setting(session, "review_mode", "all"),
        "review_percent": get_int_setting(session, "review_sample_percent", 20),
    }


def _spend_page(request: Request, staff: Staff, error: str | None = None, status: int = 200):
    with transaction() as session:
        view = spend_view(session)
    return page(request, "spend.html", staff, status, error=error, **view)


def _done(action) -> RedirectResponse | str:
    """Run an admin action; return its error message, or a redirect back to the page."""
    try:
        with transaction() as session:
            action(session)
    except (ValueError, CannotResolve) as exc:
        return str(exc)
    return RedirectResponse("/spend", status_code=303)


def _result(request, staff, outcome):
    if isinstance(outcome, str):
        return _spend_page(request, staff, outcome, 400)
    return outcome


@router.get("/spend", response_class=HTMLResponse)
def spend_page(request: Request, staff: Rep):
    return _spend_page(request, staff)


@router.post("/spend/cap")
def set_cap(request: Request, staff: Admin, cap_usd: Annotated[str, Form()] = ""):
    def action(session):
        ledger.set_cap(session, parse_usd(cap_usd), staff.id)

    return _result(request, staff, _done(action))


@router.post("/spend/reconcile")
async def record_gateway_total(request: Request, staff: Admin):
    form = await request.form()
    note = str(form.get("note", "")).strip()

    def action(session):
        if len(note) > MAX_NOTE:
            raise ValueError(f"Notes can have at most {MAX_NOTE} characters.")
        release = [int(i) for i in form.getlist("release") if str(i).isdigit()]
        amount = parse_usd(str(form.get("gateway_usd", "")))
        reconcile.record_gateway_total(session, amount, staff.id, release, note or None)

    return await run_in_threadpool(lambda: _result(request, staff, _done(action)))


@router.post("/automation/pause")
def pause(request: Request, staff: Admin):
    def action(session):
        open_blocker(session, "MANUAL_PAUSE", "Paused from the dashboard.", staff.id)

    return _result(request, staff, _done(action))


@router.post("/automation/resume")
def resume(request: Request, staff: Admin):
    """Resume after a manual pause. New turns only: handoffs stay with staff (BUD-06)."""

    def action(session):
        resolve_blocker(session, "MANUAL_PAUSE", staff.id)

    return _result(request, staff, _done(action))


@router.post("/blockers/{blocker_id}/resolve")
def resolve(request: Request, blocker_id: int, staff: Admin):
    def action(session):
        kind = session.scalar(
            select(AutomationBlocker.kind).where(
                AutomationBlocker.id == blocker_id, AutomationBlocker.resolved_at.is_(None)
            )
        )
        if kind is not None:
            resolve_blocker(session, kind, staff.id)

    return _result(request, staff, _done(action))
