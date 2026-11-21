"""Reconcile the ledger with the shared live key's month-to-date total (design §15.4,
§26.6, BUD-04, BUD-07, BUD-08). An admin enters the total from the Vercel dashboard on the
Spend screen. The key serves every Page, so its total is checked against their sum.
"""

from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.budget.blockers import open_blocker
from app.budget.periods import month_start
from app.db.models.budget import BudgetPeriod, ModelAttempt, Reconciliation

DRIFT_FLOOR_MICRO = 500_000  # 0.50 USD
DRIFT_PERCENT = 10  # of the Gateway total


def drifted(gateway_micro: int, local_micro: int, unknown_micro: int = 0) -> bool:
    """Material unexplained drift: the Gateway total is more than max(0.50 USD, 10% of it)
    outside what the ledger explains. Attempts with an unknown cost (uncertain or released)
    may add anything up to their bounds, `unknown_micro` in total."""
    limit = max(DRIFT_FLOOR_MICRO, gateway_micro * DRIFT_PERCENT // 100)
    return (
        gateway_micro < local_micro - limit or gateway_micro > local_micro + unknown_micro + limit
    )


def latest_total(session: Session) -> Reconciliation | None:
    """The newest Gateway total recorded for this month, or None."""
    return session.scalars(
        select(Reconciliation)
        .where(Reconciliation.period_start == month_start(session))
        .order_by(Reconciliation.at.desc(), Reconciliation.id.desc())
        .limit(1)
    ).first()


def record_gateway_total(
    session: Session,
    gateway_micro: int,
    user_id: int,
    release_ids: Iterable[int] = (),
    note: str | None = None,
) -> bool:
    """Store the key's Gateway total for this month and return True if it drifted from the
    sum of every Page.

    Uncertain attempts the admin marks as included in that total are released, so their
    reservations stop counting. Drift opens LEDGER_DRIFT for every Page (BUD-08).
    """
    if gateway_micro < 0:
        raise ValueError("The Gateway total cannot be negative.")
    start = month_start(session)
    # Every Page's period, locked in id order, so admissions and settlements wait.
    periods = {
        p.id: p
        for p in session.scalars(
            select(BudgetPeriod)
            .where(BudgetPeriod.period_start == start)
            .order_by(BudgetPeriod.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    }
    now = session.scalar(select(func.now()))
    released = session.scalars(
        select(ModelAttempt)
        .where(
            ModelAttempt.id.in_(list(release_ids)),
            ModelAttempt.period_id.in_(list(periods)),
            ModelAttempt.purpose == "live",
            ModelAttempt.state == "uncertain",
        )
        .with_for_update()
    ).all()
    for attempt in released:
        attempt.state, attempt.settled_at = "released", now
        periods[attempt.period_id].reserved_micro -= attempt.reserved_micro
    local = sum(p.settled_micro for p in periods.values())
    session.add(
        Reconciliation(
            period_start=start,
            gateway_micro=gateway_micro,
            local_micro=local,
            source="manual",
            actor_id=user_id,
            note=note,
        )
    )
    unknown = session.scalar(
        select(func.coalesce(func.sum(ModelAttempt.reserved_micro), 0)).where(
            ModelAttempt.period_id.in_(list(periods)),
            ModelAttempt.purpose == "live",
            ModelAttempt.state.in_(("uncertain", "released")),
        )
    )
    drift = drifted(gateway_micro, local, unknown)
    if drift:
        details = f"Gateway total {gateway_micro} vs local {local} micro-USD."
        open_blocker(session, "LEDGER_DRIFT", details, user_id)
    return drift
