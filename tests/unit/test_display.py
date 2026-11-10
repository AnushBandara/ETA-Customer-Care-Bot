"""Times and durations shown to people (app/display.py)."""

from datetime import UTC, datetime, timedelta

import pytest

from app.display import age, local


def test_local_time_is_colombo():
    assert local(datetime(2026, 11, 10, 18, 45, tzinfo=UTC)) == "2026-11-11 00:15"
    assert local(datetime(2026, 11, 10, 0, 0, tzinfo=UTC), "%H:%M") == "05:30"
    assert local(None) == "—"


@pytest.mark.parametrize(
    ("delta", "shown"),
    [(None, "—"), (timedelta(seconds=40), "40 s"), (timedelta(minutes=5, seconds=9), "5 min"),
     (timedelta(hours=2, minutes=5), "2 h 5 min"), (timedelta(days=3, hours=4), "3 d 4 h"),
     (timedelta(minutes=-90), "-1 h 30 min")],
)  # fmt: skip
def test_age(delta, shown):
    assert age(delta) == shown
