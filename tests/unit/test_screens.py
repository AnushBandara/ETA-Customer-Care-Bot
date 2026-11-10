"""Dashboard helpers that need no database (plan S14). The pages are tested in
tests/integration/test_screens.py.
"""

from datetime import UTC, date, datetime, timedelta

import pytest

from app.dashboard import common, messages_ui, overview, spend
from app.dashboard.templating import age, local, usd


@pytest.mark.parametrize(
    ("micro", "shown"),
    [(None, "—"), (0, "$0.000000"), (420, "$0.000420"), (2175, "$0.002175"),
     (999_999, "$0.999999"), (1_000_000, "$1.00"), (12_500_000, "$12.50"),
     (1_234_567_890, "$1,234.57")],
)  # fmt: skip
def test_usd_keeps_small_amounts_visible(micro, shown):
    assert usd(micro) == shown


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


@pytest.mark.parametrize(
    ("text", "micro"),
    [("12.50", 12_500_000), ("$12.50", 12_500_000), (" 1,000 ", 1_000_000_000),
     ("0", 0), ("0.000001", 1)],
)  # fmt: skip
def test_parse_usd(text, micro):
    assert common.parse_usd(text) == micro


@pytest.mark.parametrize("text", ["", "lots", "-1", "NaN", "Infinity", "100001", "0.0000001"])
def test_parse_usd_refuses(text):
    with pytest.raises(ValueError):
        common.parse_usd(text)


@pytest.mark.parametrize(
    ("target", "result"),
    [("/queue?owner=me", "/queue?owner=me"), ("", "/x"), (None, "/x"),
     ("https://evil.example/", "/x"), ("//evil.example", "/x"), ("/\\evil", "/x")],
)  # fmt: skip
def test_safe_next_stays_on_the_site(target, result):
    assert common.safe_next(target, "/x") == result


def test_overview_period():
    today = date(2026, 11, 10)
    first, third = date(2026, 11, 1), date(2026, 11, 3)
    assert overview.period("", "", today) == (date(2026, 11, 4), today)
    assert overview.period("2026-11-01", "2026-11-03", today) == (first, third)
    assert overview.period("2026-11-03", "2026-11-01", today) == (first, third)
    assert overview.period("nope", "2026-11-01", today) == (date(2026, 11, 4), today)


@pytest.mark.parametrize(
    ("kinds", "is_full", "state"),
    [(set(), False, "Running"), (set(), True, "Paused for budget"),
     ({"MANUAL_PAUSE"}, False, "Paused by staff"), ({"NO_CAP"}, False, "Paused for budget"),
     ({"META_AUTH"}, False, "Blocked by an operational issue"),
     ({"MANUAL_PAUSE", "BUDGET", "RESTORED"}, False,
      "Paused by staff, Paused for budget, Blocked by an operational issue")],
)  # fmt: skip
def test_automation_state(kinds, is_full, state):
    assert spend.automation_state(kinds, is_full) == state


def test_every_blocker_has_advice():
    assert set(spend.BLOCKER_HELP) == {"NO_CAP", "MANUAL_PAUSE", "BUDGET", "LEDGER_DRIFT",
                                       "META_AUTH", "META_PERMISSION", "RESTORED"}  # fmt: skip


def test_form_data_builds_the_save_shape():
    form = {
        "name": "Link", "description": "Sends the link.\r\nTwo lines.", "model_available": "on",
        "v.si.text": "  ", "v.en.text": "Hi {first_name}", "v.en.text_no_name": "Hi",
        "v.si-Latn.text_no_name": "Only no-name",
        "button_rows": "2", "b0.button_id": "YES", "b0.target_key": "LINK", "b0.label.en": "Yes",
        "b1.button_id": "", "b1.target_key": "",
        "trigger_rows": "3", "t0.phrase": "link please", "t0.language": "en",
        "t0.after_key": "OFFER", "t0.window_min": "30", "t1.phrase": "  ", "t2.phrase": "x",
        "t2.window_min": "soon",
    }  # fmt: skip
    data = messages_ui.form_data(form)
    assert data["description"] == "Sends the link.\nTwo lines."
    assert (data["model_available"], data["link_message"]) == (True, False)
    assert data["variants"] == {
        "si-Latn": {"text": "", "text_no_name": "Only no-name"},
        "en": {"text": "Hi {first_name}", "text_no_name": "Hi"},
    }
    labels = {"si": "", "si-Latn": "", "en": "Yes"}
    assert data["buttons"] == [{"button_id": "YES", "target_key": "LINK", "labels": labels}]
    assert data["triggers"] == [
        {"phrase": "link please", "language": "en", "after_key": "OFFER", "window_min": 30},
        {"phrase": "x", "language": None, "after_key": None, "window_min": "soon"},
    ]


@pytest.mark.parametrize(("value", "rows"), [("3", 3), ("-1", 0), ("x", 0), ("500", 100)])
def test_row_counts_are_bounded(value, rows):
    assert messages_ui._rows({"n": value}, "n") == rows
