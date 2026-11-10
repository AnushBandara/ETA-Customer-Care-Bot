"""Logging, alerts, and the watchdog without a database (plan S15). Rules and notification
cadence against PostgreSQL and the fake Telegram are in tests/integration/test_alerts.py.
"""

import asyncio
import io
import json
import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.exc import OperationalError

from app import logging as app_logging
from app.alerts import evaluate, health, telegram, watchdog
from app.config import get_settings

COLOMBO = ZoneInfo("Asia/Colombo")


@pytest.fixture
def json_logs():
    """JSON logging into a buffer; the root logger is put back afterwards."""
    root = logging.getLogger()
    level, handlers = root.level, root.handlers[:]
    buffer = io.StringIO()
    app_logging.configure(stream=buffer)
    yield buffer
    root.handlers, root.level = handlers, level


def lines(buffer: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in buffer.getvalue().splitlines()]


# --- logging -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "shown"),
    [("psid 2468013579112233", "psid [redacted]"), ("call +94 77 123 4567", "call [redacted]"),
     ("/v23.0/2468013579112233?fields=first_name", "/v23.0/[redacted]?fields=first_name"),
     ("?access_token=EAAB12&x=1", "?[redacted]&x=1"), ("Bearer abc.def", "[redacted]"),
     ("https://api.telegram.org/bot123:AA-b_c/sendMessage", "https://api.telegram.org/[redacted]"),
     ("key " + "k" * 40, "key [redacted]"),
     ("No profile for 24681357924681357.", "No profile for [redacted]."),
     ("psid:24681357924681357", "psid:[redacted]"), ("call +94 77 123 4567.", "call [redacted]."),
     ("task 550e8400-e29b-41d4-a716-446655440000 ok",) * 2, ("12.3456789012",) * 2,
     ("DETAIL:  Failing row contains (7, Nimal, hello).\n[SQL: INSERT]",
      "DETAIL: [redacted]\n[SQL: INSERT]"),
     # Internal ids, dates, times, and durations stay readable.
     ("job 12345678 at 2026-11-10 18:45 took 1234 ms",) * 2,
     ("2026-11-10T18:45:00.123456Z",) * 2, ("v1.2.345678901",) * 2],
)  # fmt: skip
def test_redact(value, shown):
    assert app_logging.redact(value) == shown


def test_scrub_drops_customer_and_secret_keys():
    event = {key: "secret" for key in app_logging.DROP} | {
        "Text": "x", "event": "sent to 2468013579112233", "conversation_id": 7, "status": "sent",
    }  # fmt: skip
    assert app_logging.scrub(None, "info", event) == {
        "event": "sent to [redacted]", "conversation_id": 7, "status": "sent",
    }  # fmt: skip


def test_scrub_reaches_nested_values_and_long_numbers():
    event = {
        "event": "Task received",
        "data": {"args": ("2468013579112233", 5), "kwargs": {"text": "hi", "job_id": 5}},
        "psid": 2468013579112233, "ok": True, "attempts": 3, "ids": (7, 8),
    }  # fmt: skip
    assert app_logging.scrub(None, "info", event) == {
        "event": "Task received",
        "data": {"args": ["[redacted]", 5], "kwargs": {"job_id": 5}},
        "psid": "[redacted]", "ok": True, "attempts": 3, "ids": [7, 8],
    }  # fmt: skip


def test_configure_writes_scrubbed_json(json_logs):
    log = logging.getLogger("app.test")
    log.info("decide %s for %s", 42, "2468013579112233", extra={"text": "hello", "event_id": 9})
    try:
        raise ValueError("token " + "t" * 40)
    except ValueError:
        log.exception("failed")
    first, second = lines(json_logs)
    assert first["event"] == "decide 42 for [redacted]"
    assert (first["level"], first["logger"], first["event_id"]) == ("info", "app.test", 9)
    assert "text" not in first and first["timestamp"].endswith("Z")
    assert "ValueError: token [redacted]" in second["exception"]
    assert "t" * 40 not in json_logs.getvalue()


def test_configure_quietens_libraries_and_takes_over_uvicorn(json_logs):
    for name in app_logging.QUIET:
        assert logging.getLogger(name).level == logging.WARNING
    logging.getLogger("httpx").info("HTTP Request: GET /2468013579112233")
    logging.getLogger("uvicorn.error").warning("worker started")
    assert [line["event"] for line in lines(json_logs)] == ["worker started"]
    assert logging.getLogger("uvicorn.error").propagate


def test_configure_twice_keeps_one_handler(json_logs):
    other = logging.NullHandler()
    logging.getLogger().addHandler(other)
    handler = app_logging.configure(stream=io.StringIO())
    ours = [h for h in logging.getLogger().handlers if getattr(h, "eta", False)]
    assert ours == [handler] and other in logging.getLogger().handlers


# --- rules without the database ------------------------------------------------------------


def at(hour: int, minute: int = 0, day: int = 10) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=COLOMBO)


@pytest.mark.parametrize(
    ("now", "start", "end", "opened"),
    [(at(11), "08:00", "23:00", at(8)), (at(8), "08:00", "23:00", at(8)),
     (at(7, 59), "08:00", "23:00", None), (at(23), "08:00", "23:00", None),
     (at(23), "20:00", "02:00", at(20)), (at(1), "20:00", "02:00", at(20, day=9)),
     (at(2), "20:00", "02:00", None), (at(12), "20:00", "02:00", None),
     (at(12), "00:00", "00:00", at(0)), (at(5), "06:00", "06:00", at(6, day=9))],
)  # fmt: skip
def test_window_start(now, start, end, opened):
    assert health.window_start(now, start, end) == opened


def test_every_rule_has_a_severity():
    assert set(health.RULES) == {
        "webhook_silent", "worker_down", "beat_down", "queue_stuck", "blocker_active",
        "send_failures", "label_permission", "budget_near_cap", "backup_failed", "review_backlog",
    }  # fmt: skip
    assert {severity for severity, _ in health.RULES.values()} == {"high", "medium", "low"}


def test_alert_texts_hold_only_the_key_summary_and_times():
    since = datetime(2026, 11, 10, 5, 0, tzinfo=UTC)
    assert evaluate.firing_text("queue_stuck", "high", "Oldest waiting 9 min", since) == (
        "[HIGH] queue_stuck: Oldest waiting 9 min. Since 2026-11-10 10:30. "
        "Open the dashboard for details."
    )
    assert evaluate.resolved_text("queue_stuck", since, since + timedelta(minutes=45)) == (
        "[RESOLVED] queue_stuck: cleared at 2026-11-10 11:15. It started 2026-11-10 10:30."
    )


# --- Telegram ------------------------------------------------------------------------------


def settings_with(**values):
    return get_settings().model_copy(update=values)


def test_telegram_not_configured_sends_nothing(monkeypatch):
    def no_http(*args, **kwargs):
        raise AssertionError("no request expected")

    monkeypatch.setattr(telegram.httpx, "post", no_http)
    for values in ({}, {"telegram_bot_token": SecretStr("1:a")}, {"telegram_chat_id": "-1"},
                   {"telegram_bot_token": SecretStr(""), "telegram_chat_id": "-1"}):  # fmt: skip
        monkeypatch.setattr(telegram, "get_settings", lambda v=values: settings_with(**v))
        assert telegram.send("x") is False


def test_telegram_unreachable_never_shows_the_token(monkeypatch):
    configured = settings_with(
        telegram_bot_token=SecretStr("123456:SECRET-token"), telegram_chat_id="-1",
        telegram_base_url="http://127.0.0.1:9",
    )  # fmt: skip
    monkeypatch.setattr(telegram, "get_settings", lambda: configured)
    with pytest.raises(telegram.TelegramError) as caught:
        telegram.send("x")
    assert "SECRET" not in str(caught.value) and caught.value.__cause__ is None
    assert str(caught.value) == "Telegram unreachable: ConnectError"


def test_notify_logs_a_failure(monkeypatch, caplog):
    def fail(text):
        raise telegram.TelegramError("Telegram answered HTTP 500")

    monkeypatch.setattr(telegram, "send", fail)
    assert evaluate.notify("x") is False
    assert "alert notification failed: Telegram answered HTTP 500" in caplog.text
    monkeypatch.setattr(telegram, "send", lambda text: True)
    assert evaluate.notify("x") is True
    monkeypatch.setattr(telegram, "send", lambda text: False)  # not configured
    assert evaluate.notify("x") is True  # nothing to deliver, nothing to retry


# --- watchdog ------------------------------------------------------------------------------


@pytest.fixture
def dog(monkeypatch):
    """A watchdog whose database is down until `state["up"]` is set."""
    state = {"up": False, "sent": [], "deliver": True, "evaluated": []}

    def heartbeat(component, instance):
        assert (component, instance) == ("dashboard", "watchdog")
        if not state["up"]:
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    def notify(text):
        state["sent"].append(text)
        return state["deliver"]

    monkeypatch.setattr(watchdog, "record_heartbeat", heartbeat)
    monkeypatch.setattr(watchdog, "notify", notify)
    monkeypatch.setattr(watchdog, "evaluate", lambda keys: state["evaluated"].append(keys))
    return watchdog.Watchdog(), state


START = datetime(2026, 11, 10, 5, 0, tzinfo=UTC)  # 10:30 in Colombo


def minutes(n: int) -> datetime:
    return START + timedelta(minutes=n)


def test_watchdog_reports_an_unreachable_database_every_30_minutes(dog):
    wd, state = dog
    wd.check(START)
    assert state["sent"] == []  # one failed check may be a slow connection
    wd.check(minutes(1))
    assert state["sent"] == [
        "[HIGH] database_down: the dashboard cannot reach the database. "
        "Since 2026-11-10 10:30. Check the machine and Docker."
    ]
    wd.check(minutes(30))
    assert len(state["sent"]) == 1 and state["evaluated"] == []
    wd.check(minutes(31))
    assert len(state["sent"]) == 2 and "Since 2026-11-10 10:30" in state["sent"][1]
    state["up"] = True
    wd.check(minutes(32))
    assert state["sent"][2] == "[RESOLVED] database_down: reachable again at 2026-11-10 11:02."
    assert state["evaluated"] == [watchdog.WATCHED]
    wd.check(minutes(33))
    assert len(state["sent"]) == 3 and wd.db_down_since is None


def test_watchdog_one_failed_check_alerts_nobody(dog):
    wd, state = dog
    wd.check(START)
    state["up"] = True
    wd.check(minutes(1))
    assert state["sent"] == [] and wd.db_down_since is None
    assert state["evaluated"] == [watchdog.WATCHED]


def test_watchdog_retries_undelivered_database_notices(dog):
    wd, state = dog
    state["deliver"] = False
    wd.check(START)
    wd.check(minutes(1))
    wd.check(minutes(2))
    assert len(state["sent"]) == 2 and wd.db_notified_at is None
    state["up"] = True
    wd.check(minutes(3))
    assert len(state["sent"]) == 2  # staff never heard of it, so no resolved notice
    assert wd.db_down_since is None

    state["up"] = False
    state["deliver"] = True
    wd.check(minutes(10))
    wd.check(minutes(11))
    assert wd.db_notified_at == minutes(11)
    state["up"], state["deliver"] = True, False
    wd.check(minutes(12))
    assert state["sent"][-1].startswith("[RESOLVED]") and wd.db_notified_at == minutes(11)
    state["deliver"] = True
    wd.check(minutes(13))
    assert state["sent"][-1].startswith("[RESOLVED]") and wd.db_notified_at is None
    assert len(state["sent"]) == 5


def test_watchdog_watches_beat_workers_and_the_queue():
    assert watchdog.WATCHED == ("beat_down", "worker_down", "queue_stuck")
    assert set(watchdog.WATCHED) <= set(health.RULES)


def test_run_waits_first_and_survives_a_failed_check(monkeypatch, caplog):
    calls = []

    class Dog:
        def check(self):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")

    async def main():
        task = asyncio.create_task(watchdog.run(interval=0.01))
        await asyncio.sleep(0)
        assert calls == []  # waits before the first check
        while len(calls) < 3:
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    monkeypatch.setattr(watchdog, "Watchdog", Dog)
    asyncio.run(main())
    assert "watchdog check failed" in caplog.text


# --- process start-up ----------------------------------------------------------------------


def test_dashboard_starts_json_logs_and_the_watchdog(monkeypatch):
    from app.dashboard import main

    events = []

    async def run():
        events.append("watchdog")
        await asyncio.Event().wait()  # until cancelled

    monkeypatch.setattr(main.app_logging, "configure", lambda: events.append("logs"))
    monkeypatch.setattr(main.watchdog, "run", run)
    with TestClient(main.app):
        pass
    assert events == ["logs", "watchdog"]


def test_webhook_starts_json_logs(monkeypatch):
    from app.webhook import main

    events = []
    monkeypatch.setattr(main.app_logging, "configure", lambda: events.append("logs"))
    with TestClient(main.app):
        pass
    assert events == ["logs"]


def test_celery_uses_json_logs(monkeypatch):
    from app.jobs import celery_app

    events = []
    monkeypatch.setattr(app_logging, "configure", lambda: events.append("logs"))
    celery_app._json_logs()
    assert events == ["logs"]


def test_database_errors_hide_parameters():
    from app.db.session import get_engine

    assert get_engine().hide_parameters is True
