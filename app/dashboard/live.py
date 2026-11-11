"""The header's live status: open cases, reviews waiting, and whether automation runs
(design §16.2). Every page shows it, and the header asks again every 20 seconds. That poll
checks the session without extending it, so a tab nobody is using still times out."""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select

from app.budget.blockers import active_blockers
from app.budget.periods import current_period, full
from app.dashboard.auth import Watch
from app.dashboard.spend import automation_state
from app.dashboard.templating import templates
from app.db.models.decisions import ReviewItem
from app.db.models.handoffs import Handoff
from app.db.session import transaction

router = APIRouter()


def live_status() -> dict:
    with transaction() as session:
        cases = session.scalar(
            select(func.count()).select_from(Handoff).where(Handoff.status == "open")
        )
        waiting = session.scalar(
            select(func.count()).select_from(ReviewItem).where(ReviewItem.status == "open")
        )
        state = automation_state(
            {b.kind for b in active_blockers(session)}, full(current_period(session))
        )
    return {"cases": cases, "reviews": waiting, "state": state, "running": state == "Running"}


templates.env.globals["live"] = live_status  # base.html shows it on every page


@router.get("/live", response_class=HTMLResponse)
def live_poll(request: Request, staff: Watch):
    """The three header parts as out-of-band swaps (see live.html)."""
    response = templates.TemplateResponse(request, "live.html", {"live": live_status()})
    response.headers["Cache-Control"] = "no-store"
    return response
