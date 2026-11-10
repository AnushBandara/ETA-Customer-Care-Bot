"""Budget periods: one row per UTC calendar month (design §6.6, §15.5, BUD-01, BUD-06).

Money is integer micro-USD.
"""

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.db.models.budget import BudgetPeriod
from app.db.session import transaction
from app.jobs.celery_app import app

# Creates this month's row with the latest cap, if it is missing. Late settlements keep
# their own period (BUD-06), so nothing else carries over.
ENSURE_CURRENT = text(
    """
    INSERT INTO budget_periods (period_start, period_end, cap_micro)
    SELECT m AT TIME ZONE 'UTC', (m + interval '1 month') AT TIME ZONE 'UTC',
           coalesce((SELECT cap_micro FROM budget_periods ORDER BY period_start DESC LIMIT 1), 0)
    FROM date_trunc('month', now() AT TIME ZONE 'UTC') AS m
    ON CONFLICT (period_start) DO NOTHING
    """
)


def current_period(session: Session, lock: bool = False) -> BudgetPeriod:
    """This month's period, created if missing. lock=True takes the row lock that serializes
    admission, settlement, cap changes, and reconciliation (design §15.2)."""
    query = select(BudgetPeriod).where(
        BudgetPeriod.period_start <= func.now(), BudgetPeriod.period_end > func.now()
    )
    if lock:
        query = query.with_for_update()
    query = query.execution_options(populate_existing=True)
    period = session.scalars(query).one_or_none()
    if period is None:  # the first call of a new month
        session.execute(ENSURE_CURRENT)
        period = session.scalars(query).one()
    return period


def lock_period(session: Session, period_id: int) -> BudgetPeriod:
    return session.get(BudgetPeriod, period_id, with_for_update=True, populate_existing=True)


def spent(period: BudgetPeriod) -> int:
    """The settled basis: the higher of the local total and the Gateway total, never their
    sum, so reconciliation cannot count a charge twice (BUD-04)."""
    return max(period.settled_micro, period.gateway_micro or 0)


def headroom(period: BudgetPeriod) -> int:
    return period.cap_micro - spent(period) - period.reserved_micro


def full(period: BudgetPeriod) -> bool:
    """Spend plus outstanding reservations reached the cap: no automated dispatch (BUD-05).
    Unlike at_cap this does not latch. It clears when reservations settle or are released."""
    return spent(period) + period.reserved_micro >= period.cap_micro


def at_cap(period: BudgetPeriod) -> bool:
    """Spend reached a cap above 0. A cap of 0 is the NO_CAP blocker's job."""
    return period.cap_micro > 0 and spent(period) >= period.cap_micro


@app.task(ignore_result=True)
def budget_period_rollover() -> None:
    """Beat task: start the new month's period with the same cap (design §15.5). An active
    BUDGET blocker stays until an admin resumes (BUD-06). Admission also creates the row,
    so a late beat never blocks a turn."""
    with transaction() as session:
        current_period(session)
