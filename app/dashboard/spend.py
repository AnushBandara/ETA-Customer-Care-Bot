"""Spend and controls: each Page's BUD-02 values, cap, pause and resume, and blockers, and
the shared live key's reconciliation (requirements §7, BUD-01 to BUD-08, design §26.6).
Everyone sees it; only admins change it."""

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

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
from app.budget.periods import current_period, full, month_start, spent
from app.config import get_settings
from app.dashboard import charts
from app.dashboard.auth import Admin, Rep, Staff
from app.dashboard.common import page, page_scope, parse_usd
from app.db.models.budget import (
    AutomationBlocker,
    BudgetPeriod,
    CapChange,
    ModelAttempt,
    Reconciliation,
)
from app.db.models.pages import Page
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
    "META_AUTH": "Meta refused the Page token. Replace it on the Pages screen, then resolve.",
    "META_PERMISSION": "A Meta permission is missing. Fix it, run Sync labels, then resolve.",
    "RESTORED": "The database was restored. Finish the reconciliation checklist, then resolve.",
    "TG_AUTH": "Telegram refused the customer bot's token. Put the right token in "
    "secrets/telegram_customer_bot_token.txt, restart, then resolve.",
    "TG_DISCONNECTED": "The Telegram account turned the bot off or took away its right to "
    "reply. Turn it back on in Telegram (Business, Chatbots), then resolve.",
    "WEB_LOGIN": "The Facebook browser is logged out or Facebook asked for a check. Log in again "
    "on the bridge computer, do the start check on the Pages screen, then resolve.",
    "WEB_BROKEN": "Facebook changed its screen, so the browser cannot find what it needs. A "
    "developer updates the bridge; then do the start check and resolve.",
}
OPERATIONAL = frozenset({
    "META_AUTH", "META_PERMISSION", "RESTORED", "TG_AUTH", "TG_DISCONNECTED", "WEB_LOGIN",
    "WEB_BROKEN",
})  # fmt: skip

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


def page_view(session, page: Page) -> dict:
    """One Page's month: the BUD-02 values, its state, and its own blockers (BUD-08)."""
    period = current_period(session, page.id)
    live = (ModelAttempt.period_id == period.id, ModelAttempt.purpose == "live")
    by_source = dict(
        session.execute(
            select(ModelAttempt.cost_source, func.coalesce(func.sum(ModelAttempt.cost_micro), 0))
            .where(*live, ModelAttempt.state == "settled")
            .group_by(ModelAttempt.cost_source)
        ).all()
    )
    blockers = active_blockers(session, page.id)  # its own and those for every Page
    used = spent(period) + period.reserved_micro
    return {
        "page": page,
        "period": period,
        "confirmed": by_source.get("confirmed", 0),
        "estimated": by_source.get("estimated", 0),
        "pending": period.reserved_micro,
        "available": max(0, period.cap_micro - used),
        "used_percent": (100 * used / period.cap_micro) if period.cap_micro else None,
        "state": automation_state({b.kind for b in blockers}, full(period)),
        "blockers": [b for b in blockers if b.page_id == page.id],
    }


def spend_view(session, pages: list[Page]) -> dict:
    """The Pages in view, and the shared live key: its Gateway total against every Page."""
    start = month_start(session)
    month = select(BudgetPeriod.id).where(BudgetPeriod.period_start == start)
    in_view = select(BudgetPeriod.id).where(BudgetPeriod.page_id.in_([p.id for p in pages]))
    live = (ModelAttempt.purpose == "live",)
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
        .where(*live, ModelAttempt.period_id.in_(month), ModelAttempt.period_id.in_(in_view))
        .group_by(day, ModelAttempt.model, ModelAttempt.outcome)
        .order_by(day.desc(), ModelAttempt.model, ModelAttempt.outcome)
    ).all()
    uncertain = session.execute(
        select(ModelAttempt, Page.name)
        .join(BudgetPeriod, BudgetPeriod.id == ModelAttempt.period_id)
        .join(Page, Page.id == BudgetPeriod.page_id)
        .where(*live, ModelAttempt.period_id.in_(month), ModelAttempt.state == "uncertain")
        .order_by(ModelAttempt.id)
    ).all()
    reconciliations = session.execute(
        select(Reconciliation, User.name)
        .outerjoin(User, User.id == Reconciliation.actor_id)
        .where(Reconciliation.period_start == start)
        .order_by(Reconciliation.id.desc())
        .limit(HISTORY)
    ).all()
    cap_changes = session.execute(
        select(CapChange, User.name, Page.name)
        .join(User, User.id == CapChange.actor_id)
        .join(BudgetPeriod, BudgetPeriod.id == CapChange.period_id)
        .join(Page, Page.id == BudgetPeriod.page_id)
        .where(BudgetPeriod.page_id.in_([p.id for p in pages]))
        .order_by(CapChange.id.desc())
        .limit(HISTORY)
    ).all()
    totals = session.execute(
        select(
            func.coalesce(func.sum(BudgetPeriod.settled_micro), 0),
            func.coalesce(func.sum(BudgetPeriod.cap_micro).filter(Page.status == "active"), 0),
        )
        .join(Page, Page.id == BudgetPeriod.page_id)
        .where(BudgetPeriod.period_start == start)
    ).one()
    period_end = session.scalar(
        select(func.max(BudgetPeriod.period_end)).where(BudgetPeriod.period_start == start)
    )
    zone = ZoneInfo(tz)
    first = start.astimezone(zone).date()
    last = max(first, datetime.now(zone).date())
    if period_end:
        last = min(last, (period_end - timedelta(microseconds=1)).astimezone(zone).date())
    cost = defaultdict(int)
    for row in by_day:
        cost[row.day] += row.cost
    return {
        "month_start": start,
        "month_end": period_end,
        "chart": charts.per_day(charts.days_between(first, last), [("Cost", cost)], bars=True),
        "pages": [page_view(session, p) for p in pages],
        "everywhere": [b for b in active_blockers(session) if b.page_id is None],
        "gateway": reconcile.latest_total(session),
        "local_total": totals[0],
        "caps_total": totals[1],
        "near": get_int_setting(session, "near_cap_warning_percent", DEFAULT_NEAR_CAP),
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
        view = spend_view(session, page_scope(session, request))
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
def set_cap(
    request: Request, staff: Admin,
    page_id: Annotated[str, Form()] = "", cap_usd: Annotated[str, Form()] = "",
):  # fmt: skip
    def action(session):
        page = session.get(Page, page_id)
        if page is None or page.status != "active":
            raise ValueError("Choose a connected Page.")
        ledger.set_cap(session, page.id, parse_usd(cap_usd), staff.id)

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
def pause(request: Request, staff: Admin, page_id: Annotated[str, Form()] = ""):
    """Pause one Page, or every Page when no page_id is given."""

    def action(session):
        target = _page_or_all(session, page_id)
        open_blocker(session, "MANUAL_PAUSE", "Paused from the dashboard.", staff.id, target)

    return _result(request, staff, _done(action))


@router.post("/automation/resume")
def resume(request: Request, staff: Admin, page_id: Annotated[str, Form()] = ""):
    """Resume after a manual pause. New turns only: handoffs stay with staff (BUD-06)."""

    def action(session):
        resolve_blocker(session, "MANUAL_PAUSE", staff.id, _page_or_all(session, page_id))

    return _result(request, staff, _done(action))


@router.post("/blockers/{blocker_id}/resolve")
def resolve(request: Request, blocker_id: int, staff: Admin):
    def action(session):
        row = session.execute(
            select(AutomationBlocker.kind, AutomationBlocker.page_id).where(
                AutomationBlocker.id == blocker_id, AutomationBlocker.resolved_at.is_(None)
            )
        ).one_or_none()
        if row is not None:
            resolve_blocker(session, row.kind, staff.id, row.page_id)

    return _result(request, staff, _done(action))


def _page_or_all(session, page_id: str) -> str | None:
    if not page_id:
        return None
    page = session.get(Page, page_id)
    if page is None or page.status != "active":
        raise ValueError("Choose a connected Page.")
    return page.id
