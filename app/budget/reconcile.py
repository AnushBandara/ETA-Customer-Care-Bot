"""Reconcile the ledger with the Gateway key's month-to-date total (design §15.4, BUD-04,
BUD-07). An admin enters the total from the Vercel dashboard on the Spend screen (S14).
"""

from collections.abc import Iterable

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.budget.blockers import open_blocker
from app.budget.periods import at_cap, current_period
from app.db.models.budget import ModelAttempt, Reconciliation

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


def record_gateway_total(
    session: Session,
    gateway_micro: int,
    user_id: int,
    release_ids: Iterable[int] = (),
    note: str | None = None,
) -> bool:
    """Store the Gateway total for this month and return True if it drifted.

    Uncertain attempts the admin marks as included in that total are released, so their
    reservations stop counting. Admission then uses the higher of the two totals, never
    their sum (design §15.2). Drift opens LEDGER_DRIFT; spend at the cap latches BUDGET.
    """
    if gateway_micro < 0:
        raise ValueError("The Gateway total cannot be negative.")
    period = current_period(session, lock=True)
    now = session.scalar(select(func.now()))
    released = session.scalars(
        update(ModelAttempt)
        .where(
            ModelAttempt.id.in_(list(release_ids)),
            ModelAttempt.period_id == period.id,
            ModelAttempt.purpose == "live",
            ModelAttempt.state == "uncertain",
        )
        .values(state="released", settled_at=now)
        .returning(ModelAttempt.reserved_micro)
    ).all()
    period.reserved_micro -= sum(released)
    period.gateway_micro, period.gateway_checked_at = gateway_micro, now
    local = period.settled_micro
    session.add(
        Reconciliation(
            period_id=period.id,
            gateway_micro=gateway_micro,
            local_micro=local,
            source="manual",
            actor_id=user_id,
            note=note,
        )
    )
    unknown = session.scalar(
        select(func.coalesce(func.sum(ModelAttempt.reserved_micro), 0)).where(
            ModelAttempt.period_id == period.id,
            ModelAttempt.purpose == "live",
            ModelAttempt.state.in_(("uncertain", "released")),
        )
    )
    drift = drifted(gateway_micro, local, unknown)
    if drift:
        details = f"Gateway total {gateway_micro} vs local {local} micro-USD."
        open_blocker(session, "LEDGER_DRIFT", details, user_id)
    if at_cap(period):
        open_blocker(session, "BUDGET", "Reconciled spend reached the monthly cap.", user_id)
    return drift
