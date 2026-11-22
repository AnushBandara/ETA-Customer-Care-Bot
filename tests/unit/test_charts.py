"""The per-day chart sizes (app/dashboard/charts.py)."""

from datetime import date

import pytest

from app.dashboard import charts

D1, D2, D3 = date(2026, 11, 1), date(2026, 11, 2), date(2026, 11, 3)


@pytest.mark.parametrize(
    ("value", "top"),
    [(0, 2), (1, 2), (2, 2), (3, 4), (5, 6), (9, 10), (10, 10), (11, 20), (21, 40),
     (100, 100), (101, 200), (2175, 4000)],
)  # fmt: skip
def test_nice_max_is_round_and_halves_to_a_whole_number(value, top):
    assert charts.nice_max(value) == top
    assert top >= value and (top / 2) == int(top / 2)


def test_days_between_is_inclusive():
    assert charts.days_between(D1, D3) == [D1, D2, D3]
    assert charts.days_between(D1, D1) == [D1]


def test_lines_place_each_day_in_the_middle_of_its_slot():
    c = charts.per_day([D1, D2], [("In", {D1: 4}), ("Out", {D2: 1})])
    assert c["top"] == 4 and c["names"] == ["In", "Out"]
    assert c["lines"] == ["25.0,0.0 75.0,100.0", "25.0,100.0 75.0,75.0"]
    assert c["rows"] == [(D1, [4, 0]), (D2, [0, 1])]  # missing days count as 0
    assert [(x, w) for x, w, _ in c["hits"]] == [(0.0, 50.0), (50.0, 50.0)]
    assert c["columns"] == [] and c["ticks"] == [D1, D2]


def test_bars_skip_empty_days_and_grow_from_the_baseline():
    c = charts.per_day([D1, D2, D3], [("Cost", {D2: 3000})], bars=True)
    assert c["top"] == 4000 and c["lines"] == []
    [bar] = c["columns"]
    assert bar["y"] + bar["h"] == 100 and bar["h"] == 75.0
    assert bar["x"] + bar["w"] / 2 == pytest.approx(50.0)
    assert c["ticks"] == [D1, D2, D3]


def test_no_data_still_draws_an_empty_chart():
    c = charts.per_day([D1, D2], [("In", {})])
    assert c["top"] == 2 and c["lines"] == ["25.0,100.0 75.0,100.0"]
