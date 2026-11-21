"""Alert rules, notification cadence, and the watchdog against PostgreSQL and the fake
Telegram (plan S15.6). The rule tests run inside one transaction that rolls back, after
emptying the tables they read, so leftovers from other tests never count.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import delete, func, insert, select, text, update

from app.alerts import evaluate, health, telegram, watchdog, wording
from app.budget.periods import current_period
from app.config import get_settings
from app.db.models.budget import AutomationBlocker
from app.db.models.decisions import ReviewItem
from app.db.models.handoffs import ContactLabel
from app.db.models.jobs import Job
from app.db.models.pages import Page
from app.db.models.system import Alert, Heartbeat, Setting
from app.db.session import SessionLocal, get_engine, transaction
from app.display import local
from tests.support.rows import Rows

NOW = datetime(2026, 11, 10, 6, 0, tzinfo=UTC)  # 11:30 in Colombo, inside 08:00-23:00
EMPTIED = "heartbeats, alerts, jobs, events, contact_labels, automation_blockers"


@pytest.fixture
def db():
    with SessionLocal(bind=get_engine()) as session:
        session.execute(text(f"TRUNCATE {EMPTIED} CASCADE"))
        yield session
        session.rollback()


@pytest.fixture
def tg(fake_telegram, monkeypatch):
    configured = get_settings().model_copy(
        update={"telegram_base_url": fake_telegram.url, "telegram_chat_id": "-100",
                "telegram_bot_token": SecretStr("123456:test-bot-token")}
    )  # fmt: skip
    monkeypatch.setattr(telegram, "get_settings", lambda: configured)
    return fake_telegram


def sent(tg) -> list[str]:
    return [call["body"]["text"] for call in tg.calls("/sendMessage")]


def ago(**delta) -> datetime:
    return NOW - timedelta(**delta)


def beat(session, component: str, instance: str, at) -> None:
    session.add(Heartbeat(component=component, instance=instance, at=at))
    session.flush()


# --- each rule fires and resolves ------------------------------------------------------------


def test_webhook_silent(db):
    rows = Rows(db)
    assert health.webhook_silent(db, NOW) == "Facebook has not sent any message yet."
    db.merge(Setting(key="active_hours", value={"start": "11:15", "end": "23:00"}))
    assert health.webhook_silent(db, NOW) is None  # active hours began 15 minutes ago
    db.merge(Setting(key="active_hours", value={"start": "12:00", "end": "23:00"}))
    assert health.webhook_silent(db, NOW) is None  # outside active hours
    db.merge(Setting(key="active_hours", value={"start": "08:00", "end": "23:00"}))
    rows.event(ago(minutes=45))
    since = local(ago(minutes=45))
    assert health.webhook_silent(db, NOW) == f"No message from Facebook since {since} (45 min ago)."
    rows.event(ago(minutes=29))
    assert health.webhook_silent(db, NOW) is None


def test_the_silence_alert_waits_as_long_as_the_setting_says(db):
    rows = Rows(db)
    rows.event(ago(minutes=45))
    assert health.webhook_silent(db, NOW) is not None  # the default is 30 minutes
    db.merge(Setting(key="webhook_silent_minutes", value=60))
    assert health.webhook_silent(db, NOW) is None
    rows.event(ago(minutes=10))
    db.merge(Setting(key="webhook_silent_minutes", value=5))
    assert "10 min ago" in health.webhook_silent(db, NOW)
    db.merge(Setting(key="webhook_silent_minutes", value="nonsense"))
    assert health.webhook_silent(db, NOW) is None  # back to 30 minutes
    db.merge(Setting(key="webhook_silent_minutes", value=0))
    assert health.webhook_silent(db, NOW) is not None  # never less than a minute


@pytest.mark.parametrize("component", ["worker", "beat"])
def test_heartbeat_rules(db, component):
    rule = health.RULES[f"{component}_down"][1]
    name = {"worker": "worker", "beat": "scheduler"}[component]
    assert rule(db, NOW) == f"No {name} has reported in yet."
    beat(db, component, "a", ago(seconds=30))
    assert rule(db, NOW) is None
    beat(db, component, "b", ago(minutes=5))
    assert rule(db, NOW) == f"1 of 2 {name} programs has stopped reporting, the longest for 5 min."
    beat(db, component, "c", ago(minutes=7))
    assert rule(db, NOW) == f"2 of 3 {name} programs have stopped reporting, the longest for 7 min."
    db.execute(update(Heartbeat).values(at=ago(minutes=1)))
    assert rule(db, NOW) is None


def test_beats_of_other_components_do_not_count(db):
    beat(db, "worker", "w", ago(minutes=1))
    beat(db, "dashboard", "watchdog", ago(hours=1))
    beat(db, "backup", "backup", ago(days=3))
    assert health.worker_down(db, NOW) is None


def test_queue_stuck(db):
    def job(kind: str, due: datetime, status: str = "pending") -> None:
        db.add(Job(kind=kind, queue="inbound", idempotency_key=str(uuid.uuid4()),
                   status=status, due_at=due))  # fmt: skip
        db.flush()

    job("decide", ago(minutes=4))
    job("label_sync", ago(hours=2))  # not a reply job
    job("send", ago(hours=2), status="done")
    job("send", NOW + timedelta(hours=1))  # not due yet
    assert health.queue_stuck(db, NOW) is None
    job("send", ago(minutes=6))
    assert health.queue_stuck(db, NOW) == "The oldest reply has been waiting 6 min."
    db.merge(Setting(key="reply_deadline_seconds", value=600))
    assert health.queue_stuck(db, NOW) is None


def test_blocker_active(db):
    assert health.blocker_active(db, NOW) is None
    db.add(Page(id="p-alerts", name="Shop LK", status="active"))
    db.flush()
    db.add_all([AutomationBlocker(kind="META_AUTH", page_id="p-alerts"),
                AutomationBlocker(kind="BUDGET")])  # fmt: skip
    db.flush()
    # A blocker for one Page names it; one for every Page does not (§26.7).
    assert health.blocker_active(db, NOW) == (
        "Reason: the AI budget is used up, Facebook refused the Page token (Shop LK)."
    )
    db.execute(update(AutomationBlocker).values(resolved_at=func.now()))
    assert health.blocker_active(db, NOW) is None


def test_send_failures(db):
    rows = Rows(db)
    for _ in range(4):
        rows.outbound("failed", ago(minutes=5))
    rows.outbound("uncertain", ago(minutes=20))  # too old
    rows.outbound("sent", ago(minutes=1))
    assert health.send_failures(db, NOW) is None
    rows.outbound("uncertain", ago(minutes=14))
    assert health.send_failures(db, NOW) == (
        "5 replies failed or were not confirmed in the last 15 min."
    )


def test_label_permission(db):
    rows = Rows(db)
    label = ContactLabel(conversation_id=rows.conv.id, label_key="HUMAN_NEEDED", desired=True,
                         desired_seq=1, sync_status="failed_retrying")  # fmt: skip
    db.add(label)
    db.flush()
    assert health.label_permission(db, NOW) is None
    label.sync_status = "failed_permission"
    db.flush()
    assert health.label_permission(db, NOW) == (
        "1 customer label could not be set because a permission is missing."
    )


def test_budget_near_cap(db):
    # Only the Pages of this test, so other connected Pages cannot add to the message.
    db.execute(update(Page).where(Page.status == "active").values(status="removed"))
    db.add_all([Page(id="p-near", name="Shop LK", status="active"),
                Page(id="p-far", name="Shop IN", status="active")])  # fmt: skip
    db.flush()
    current_period(db, "p-far").cap_micro = 10_000  # nothing spent
    period = current_period(db, "p-near")
    period.cap_micro, period.settled_micro, period.reserved_micro = 0, 5_000, 0
    assert health.budget_near_cap(db, NOW) is None  # no cap: the NO_CAP blocker alerts
    period.cap_micro, period.settled_micro, period.reserved_micro = 10_000, 7_000, 900
    assert health.budget_near_cap(db, NOW) is None
    period.reserved_micro = 1_000  # spent plus reserved counts
    assert health.budget_near_cap(db, NOW) == (
        "The AI budget is nearly used: Shop LK 80% (warning at 80%)."
    )
    db.merge(Setting(key="near_cap_warning_percent", value=90))
    assert health.budget_near_cap(db, NOW) is None
    period.settled_micro = 9_500  # each Page against its own cap (BUD-08)
    assert health.budget_near_cap(db, NOW) == (
        "The AI budget is nearly used: Shop LK 105% (warning at 90%)."
    )


def test_backup_failed(db):
    assert health.backup_failed(db, NOW) == "No backup has finished yet."
    beat(db, "backup", "backup", ago(hours=27))
    assert health.backup_failed(db, NOW) == "The last good backup was 1 d 3 h ago."
    db.execute(update(Heartbeat).values(at=ago(hours=25)))
    assert health.backup_failed(db, NOW) is None


def test_review_backlog(db):
    rows = Rows(db)
    assert health.review_backlog(db, NOW) is None
    old = ReviewItem(outbound_id=rows.outbound("sent", ago(hours=30)).id, created_at=ago(hours=30))
    done = ReviewItem(outbound_id=rows.outbound("sent", ago(days=3)).id, created_at=ago(days=3),
                      status="done", verdict="correct", reviewed_at=ago(days=2))  # fmt: skip
    fresh = ReviewItem(outbound_id=rows.outbound("sent", ago(hours=1)).id, created_at=ago(hours=1))
    db.add_all([old, done, fresh])
    db.flush()
    assert health.review_backlog(db, NOW) == (
        "2 replies are waiting for review, the oldest for 1 d 6 h."
    )
    fresh.created_at = ago(hours=30)
    old.status, old.verdict, old.reviewed_at = "done", "correct", NOW
    db.flush()
    assert (
        health.review_backlog(db, NOW) == "1 reply is waiting for review, the oldest for 1 d 6 h."
    )
    fresh.status, fresh.verdict, fresh.reviewed_at = "done", "correct", NOW
    db.flush()
    assert health.review_backlog(db, NOW) is None


# --- notification cadence --------------------------------------------------------------------


@pytest.fixture
def fake_rule(monkeypatch):
    """A rule whose summary the test sets: `state["summary"]`."""
    state = {"summary": "3 things wrong"}
    monkeypatch.setitem(health.RULES, "t_rule", ("low", lambda session, now: state["summary"]))
    return state


def shift_notified(session, **delta) -> None:
    session.execute(
        update(Alert).where(Alert.key == "t_rule")
        .values(last_notified_at=Alert.last_notified_at - timedelta(**delta))
    )  # fmt: skip


def test_notifies_on_start_every_30_minutes_and_on_resolve(db, tg, fake_rule):
    evaluate.evaluate_one(db, "t_rule")
    alert = db.get(Alert, "t_rule")
    now = db.scalar(select(func.now()))
    assert (alert.status, alert.summary, alert.first_at, alert.last_notified_at) == (
        "firing", "3 things wrong", now, now,
    )  # fmt: skip
    half_hour = timedelta(minutes=30)
    assert sent(tg) == [wording.firing_text("t_rule", "low", "3 things wrong", now, now, half_hour)]

    fake_rule["summary"] = "4 things wrong"
    evaluate.evaluate_one(db, "t_rule")
    assert len(sent(tg)) == 1 and alert.summary == "4 things wrong"  # banner updates
    shift_notified(db, minutes=29)
    evaluate.evaluate_one(db, "t_rule")
    assert len(sent(tg)) == 1
    shift_notified(db, minutes=1)
    evaluate.evaluate_one(db, "t_rule")
    assert sent(tg)[1].startswith("🔵 NOTICE (reminder) · T rule\n4 things wrong")

    fake_rule["summary"] = None
    evaluate.evaluate_one(db, "t_rule")
    assert alert.status == "resolved"
    assert sent(tg)[2] == evaluate.resolved_text("t_rule", now, now)
    evaluate.evaluate_one(db, "t_rule")
    assert len(sent(tg)) == 3

    fake_rule["summary"] = "back again"
    db.execute(update(Alert).values(first_at=Alert.first_at - timedelta(hours=1)))
    evaluate.evaluate_one(db, "t_rule")
    assert (alert.status, alert.first_at) == ("firing", now)  # a new episode
    assert len(sent(tg)) == 4


def test_reminders_follow_the_repeat_setting(db, tg, fake_rule):
    db.merge(Setting(key="alert_repeat_minutes", value=10))
    evaluate.evaluate_one(db, "t_rule")
    assert "I will remind you every 10 min" in sent(tg)[0]
    shift_notified(db, minutes=9)
    evaluate.evaluate_one(db, "t_rule")
    assert len(sent(tg)) == 1
    shift_notified(db, minutes=1)
    evaluate.evaluate_one(db, "t_rule")
    assert len(sent(tg)) == 2 and "Next reminder in 10 min." in sent(tg)[1]
    db.merge(Setting(key="alert_repeat_minutes", value="often"))  # unusable: back to 30
    shift_notified(db, minutes=29)
    evaluate.evaluate_one(db, "t_rule")
    assert len(sent(tg)) == 2
    shift_notified(db, minutes=1)
    evaluate.evaluate_one(db, "t_rule")
    assert len(sent(tg)) == 3 and "Next reminder in 30 min." in sent(tg)[2]


def test_a_rule_that_never_fired_writes_no_row(db, tg, fake_rule):
    fake_rule["summary"] = None
    evaluate.evaluate_one(db, "t_rule")
    assert db.get(Alert, "t_rule") is None and sent(tg) == []


def test_an_undelivered_notification_is_retried(db, tg, fake_rule):
    tg.script({"status": 500})
    evaluate.evaluate_one(db, "t_rule")
    alert = db.get(Alert, "t_rule")
    assert alert.status == "firing" and alert.last_notified_at is None  # the banner still shows
    evaluate.evaluate_one(db, "t_rule")
    assert alert.last_notified_at is not None and len(sent(tg)) == 2


def test_an_undelivered_resolve_is_retried(db, tg, fake_rule):
    evaluate.evaluate_one(db, "t_rule")
    fake_rule["summary"] = None
    tg.script({"status": 429})
    evaluate.evaluate_one(db, "t_rule")
    alert = db.get(Alert, "t_rule")
    assert alert.status == "resolved" and alert.last_notified_at is not None  # owed
    evaluate.evaluate_one(db, "t_rule")
    assert alert.last_notified_at is None
    first_lines = [m.splitlines()[0] for m in sent(tg)]
    assert first_lines == ["🔵 NOTICE · T rule"] + ["✅ Fixed · T rule"] * 2
    evaluate.evaluate_one(db, "t_rule")
    assert len(sent(tg)) == 3


def test_an_alert_nobody_heard_about_resolves_quietly(db, tg, fake_rule):
    tg.script({"status": 500})
    evaluate.evaluate_one(db, "t_rule")
    fake_rule["summary"] = None
    evaluate.evaluate_one(db, "t_rule")
    assert db.get(Alert, "t_rule").status == "resolved"
    assert len(tg.calls("/sendMessage")) == 1  # only the failed firing notice


def test_without_telegram_the_banner_still_updates(db, fake_rule):
    evaluate.evaluate_one(db, "t_rule")
    alert = db.get(Alert, "t_rule")
    assert alert.status == "firing" and alert.summary == "3 things wrong"


# --- committed runs: evaluate_alerts and the watchdog -----------------------------------------


@pytest.fixture
def restored():
    """Put heartbeats and alerts back as they were."""
    saved = {model: _rows(model) for model in (Heartbeat, Alert)}
    yield
    with transaction() as session:
        for model, rows in saved.items():
            session.execute(delete(model))
            if rows:
                session.execute(insert(model), rows)


def _rows(model) -> list[dict]:
    with transaction() as session:
        return [dict(row) for row in session.execute(select(model.__table__)).mappings()]


def test_a_broken_rule_does_not_stop_the_others(restored, tg, monkeypatch, caplog):
    def broken(session, now):
        raise RuntimeError("bad rule")

    monkeypatch.setitem(health.RULES, "t_broken", ("high", broken))
    monkeypatch.setitem(health.RULES, "t_rule", ("low", lambda session, now: "on"))
    evaluate.evaluate(["t_broken", "t_rule"])
    with transaction() as session:
        assert session.get(Alert, "t_rule").status == "firing"
        assert session.get(Alert, "t_broken") is None
    assert "alert rule t_broken failed" in caplog.text
    [message] = sent(tg)
    assert message.startswith("🔵 NOTICE · T rule\non")


def test_evaluate_alerts_runs_every_rule(restored, tg, caplog):
    evaluate.evaluate_alerts()
    assert "alert rule" not in caplog.text
    titles = {message.splitlines()[0].split(" · ")[1] for message in sent(tg)}
    with transaction() as session:
        firing = set(session.scalars(select(Alert.key).where(Alert.status == "firing")))
    assert titles <= {wording.title_of(key) for key in firing} and firing <= set(health.RULES)


def test_watchdog_detects_a_stale_beat_and_its_recovery(restored, tg):
    with transaction() as session:
        session.execute(delete(Heartbeat))
        session.execute(delete(Alert))
        beat(session, "beat", "beat", func.now() - timedelta(minutes=5))
        beat(session, "worker", "w1", func.now())
    dog = watchdog.Watchdog()
    dog.check()
    [message] = [m for m in sent(tg) if "The scheduler stopped" in m]
    assert message.startswith("🔴 URGENT · The scheduler stopped\n")
    assert "1 of 1 scheduler program has stopped reporting, the longest for 5" in message
    assert not [m for m in sent(tg) if "A background worker stopped" in m]
    with transaction() as session:
        assert session.get(Alert, "beat_down").status == "firing"
        # The watchdog's own heartbeat (design §17.2).
        assert session.get(Heartbeat, ("dashboard", "watchdog")) is not None
        session.execute(
            update(Heartbeat).where(Heartbeat.component == "beat").values(at=func.now())
        )
    dog.check()
    assert [m for m in sent(tg) if m.startswith("✅ Fixed · The scheduler stopped")]
    assert dog.db_down_since is None
