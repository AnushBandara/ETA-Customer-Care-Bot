"""Budget arithmetic that needs no database (plan S11). The ledger flows are in
tests/integration/test_budget.py.
"""

from types import SimpleNamespace

import pytest

from app.budget import blockers, ledger, periods, reconcile
from app.db.models.budget import ModelPrice
from app.jobs.celery_app import app as celery
from app.jobs.tasks import HANDLERS

PRICE = ModelPrice(
    price_version="v", model="m", input_per_mtok=1_000_000, output_per_mtok=4_000_000
)


def period(cap=0, settled=0, reserved=0, gateway=None):
    return SimpleNamespace(
        cap_micro=cap, settled_micro=settled, reserved_micro=reserved, gateway_micro=gateway
    )


@pytest.mark.parametrize(
    ("max_in", "max_out", "bound"),
    [
        (1500, 60, 2175),  # (1500 + 240) × 1.25
        (0, 0, 0),
        (1, 0, 2),  # 1.25 rounds up
        (4, 0, 5),  # exact
    ],
)
def test_cost_bound(max_in, max_out, bound):
    assert ledger.cost_bound(max_in, max_out, PRICE) == bound


def test_cost_bound_at_real_prices():
    # $3 and $15 per million tokens: (1500 × 3 + 60 × 15) × 1.25 = 6,750 micro-USD.
    price = ModelPrice(input_per_mtok=3_000_000, output_per_mtok=15_000_000)
    assert ledger.cost_bound(1500, 60, price) == 6750


@pytest.mark.parametrize(
    ("tokens_in", "tokens_out", "cost"), [(1000, 10, 1040), (0, 0, 0), (1, 1, 5)]
)
def test_usage_cost(tokens_in, tokens_out, cost):
    assert ledger.usage_cost(tokens_in, tokens_out, PRICE) == cost


def test_usage_cost_rounds_up():
    price = ModelPrice(input_per_mtok=1, output_per_mtok=1)
    assert ledger.usage_cost(1, 0, price) == 1


@pytest.mark.parametrize(
    ("p", "spent"),
    [
        (period(settled=300), 300),
        (period(settled=300, gateway=200), 300),
        (period(settled=300, gateway=320), 320),  # the higher, never 620
        (period(gateway=0), 0),
    ],
)
def test_spent_uses_the_higher_total(p, spent):
    assert periods.spent(p) == spent


def test_headroom_counts_reservations():
    assert periods.headroom(period(cap=1000, settled=300, reserved=200, gateway=400)) == 400


@pytest.mark.parametrize(
    ("p", "at_cap"),
    [
        (period(cap=1000, settled=999), False),
        (period(cap=1000, settled=1000), True),
        (period(cap=1000, settled=1001), True),
        (period(cap=1000, gateway=1000), True),
        (period(cap=1000, settled=900, reserved=500), False),  # reservations never latch
        (period(cap=0), False),  # NO_CAP covers a cap of 0
    ],
)
def test_at_cap(p, at_cap):
    assert periods.at_cap(p) == at_cap


@pytest.mark.parametrize(
    ("gateway", "local", "drift"),
    [
        (1_000_000, 1_000_000, False),
        (1_000_000, 500_000, False),  # exactly 0.50 USD
        (1_000_000, 499_999, True),
        (0, 500_001, True),
        (10_000_000, 9_000_000, False),  # exactly 10%
        (10_000_000, 8_999_999, True),
        (10_000_000, 11_000_000, False),
        (10_000_000, 11_000_001, True),
    ],
)
def test_drift_threshold(gateway, local, drift):
    assert reconcile.drifted(gateway, local) == drift


@pytest.mark.parametrize(
    ("gateway", "local", "unknown", "drift"),
    [
        (1_500_000, 0, 1_000_000, False),  # within the unknown bounds plus 0.50 USD
        (1_500_001, 0, 1_000_000, True),
        (0, 0, 1_000_000, False),  # the unknown attempts may have cost nothing
        (0, 500_001, 1_000_000, True),  # local is settled: the Gateway cannot be lower
    ],
)
def test_drift_allows_for_unknown_costs(gateway, local, unknown, drift):
    assert reconcile.drifted(gateway, local, unknown) == drift


@pytest.mark.parametrize(
    ("p", "full"),
    [
        (period(cap=1000, settled=500, reserved=499), False),
        (period(cap=1000, settled=500, reserved=500), True),
        (period(cap=1000, gateway=600, settled=100, reserved=400), True),
        (period(cap=0), True),
    ],
)
def test_full(p, full):
    assert periods.full(p) == full


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("NO_CAP", "BUDGET_PAUSED"),
        ("BUDGET", "BUDGET_PAUSED"),
        ("LEDGER_DRIFT", "BUDGET_PAUSED"),
        ("MANUAL_PAUSE", "MANUAL_PAUSE"),
        ("META_AUTH", "MANUAL_PAUSE"),
        ("META_PERMISSION", "MANUAL_PAUSE"),
        ("RESTORED", "MANUAL_PAUSE"),
    ],
)
def test_pause_reasons(kind, reason):
    assert blockers.pause_reason(kind) == reason


def test_blocker_handoff_handler_and_rollover_task_are_registered():
    assert HANDLERS["blocker_handoff"] is blockers.handle_blocker_handoff
    assert periods.budget_period_rollover.name in celery.tasks
    assert {"app.budget.blockers", "app.budget.periods"} <= set(celery.conf.include)
