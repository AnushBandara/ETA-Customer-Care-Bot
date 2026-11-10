"""Alert rules, notification cadence, and the watchdog against PostgreSQL and the fake
Telegram (plan S15.6). The rule tests run inside one transaction that rolls back, after
emptying the tables they read, so leftovers from other tests never count.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import delete, func, insert, select, text, update

from app.alerts import evaluate, health, telegram, watchdog
from app.budget.periods import current_period
from app.config import get_settings
from app.db.models.budget import AutomationBlocker
from app.db.models.conversations import Conversation, Event
from app.db.models.decisions import Decision, OutboundMessage, ReviewItem
from app.db.models.handoffs import ContactLabel
from app.db.models.jobs import Job
from app.db.models.system import Alert, Heartbeat, Setting
from app.db.models.users import User
from app.db.session import SessionLocal, get_engine, transaction
from app.messages import versions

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


class Rows:
    """Minimal rows for the rules that count outbound messages, reviews, and labels."""

    def __init__(self, session):
        self.session = session
        user = User(email=f"{uuid.uuid4()}@alerts.test", name="A", role="admin", password_hash="x")
        session.add(user)
        session.flush()
        self.message_id = versions.create_message(session, "T_ALERT", "Alert", user.id).id
        self.conv = Conversation(page_id="alerts-page", psid="p1")
        session.add(self.conv)
        session.flush()

    def event(self, received_at: datetime) -> Event:
        event = Event(
            page_id="alerts-page", source_key=str(uuid.uuid4()), conversation_id=self.conv.id,
            kind="text", direction="in", meta_ts=received_at, received_at=received_at,
        )  # fmt: skip
        self.session.add(event)
        self.session.flush()
        return event

    def outbound(self, status: str, at: datetime) -> OutboundMessage:
        decision = Decision(
            conversation_id=self.conv.id, trigger_event_id=self.event(at).id, revision=1,
            path="rule", status="sent",
        )  # fmt: skip
        self.session.add(decision)
        self.session.flush()
        out = OutboundMessage(
            decision_id=decision.id, conversation_id=self.conv.id, message_id=self.message_id,
            status=status, dispatched_at=at,
        )  # fmt: skip
        self.session.add(out)
        self.session.flush()
        return out


def beat(session, component: str, instance: str, at) -> None:
    session.add(Heartbeat(component=component, instance=instance, at=at))
    session.flush()


# --- each rule fires and resolves ------------------------------------------------------------


def test_webhook_silent(db):
    rows = Rows(db)
    assert health.webhook_silent(db, NOW) == "No webhook event yet"
    db.merge(Setting(key="active_hours", value={"start": "11:15", "end": "23:00"}))
    assert health.webhook_silent(db, NOW) is None  # active hours began 15 minutes ago
    db.merge(Setting(key="active_hours", value={"start": "12:00", "end": "23:00"}))
    assert health.webhook_silent(db, NOW) is None  # outside active hours
    db.merge(Setting(key="active_hours", value={"start": "08:00", "end": "23:00"}))
    rows.event(ago(minutes=45))
    assert health.webhook_silent(db, NOW) == "No webhook event for 45 min"
    rows.event(ago(minutes=29))
    assert health.webhook_silent(db, NOW) is None


@pytest.mark.parametrize("component", ["worker", "beat"])
def test_heartbeat_rules(db, component):
    rule = health.RULES[f"{component}_down"][1]
    assert rule(db, NOW) == f"No {component} heartbeat recorded"
    beat(db, component, "a", ago(seconds=30))
    assert rule(db, NOW) is None
    beat(db, component, "b", ago(minutes=5))
    assert rule(db, NOW) == f"1 of 2 {component} heartbeats silent, the oldest for 5 min"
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
    assert health.queue_stuck(db, NOW) == "Oldest pending reply job waiting 6 min"
    db.merge(Setting(key="reply_deadline_seconds", value=600))
    assert health.queue_stuck(db, NOW) is None


def test_blocker_active(db):
    assert health.blocker_active(db, NOW) is None
    db.add_all([AutomationBlocker(kind="META_AUTH"), AutomationBlocker(kind="BUDGET")])
    db.flush()
    assert health.blocker_active(db, NOW) == "Automated replies stopped: BUDGET, META_AUTH"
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
    assert health.send_failures(db, NOW) == "5 failed or uncertain sends in 15 min"


def test_label_permission(db):
    rows = Rows(db)
    label = ContactLabel(conversation_id=rows.conv.id, label_key="HUMAN_NEEDED", desired=True,
                         desired_seq=1, sync_status="failed_retrying")  # fmt: skip
    db.add(label)
    db.flush()
    assert health.label_permission(db, NOW) is None
    label.sync_status = "failed_permission"
    db.flush()
    assert health.label_permission(db, NOW) == "1 labels failed for lack of permission"


def test_budget_near_cap(db):
    period = current_period(db)
    period.cap_micro, period.settled_micro, period.reserved_micro = 0, 5_000, 0
    period.gateway_micro = None
    assert health.budget_near_cap(db, NOW) is None  # no cap: the NO_CAP blocker alerts
    period.cap_micro, period.settled_micro, period.reserved_micro = 10_000, 7_000, 900
    assert health.budget_near_cap(db, NOW) is None
    period.reserved_micro = 1_000  # spent plus reserved counts
    assert health.budget_near_cap(db, NOW) == "Model budget 80% used (warning at 80%)"
    db.merge(Setting(key="near_cap_warning_percent", value=90))
    assert health.budget_near_cap(db, NOW) is None
    period.gateway_micro = 9_500  # the higher of the local and Gateway totals
    assert health.budget_near_cap(db, NOW) == "Model budget 105% used (warning at 90%)"


def test_backup_failed(db):
    assert health.backup_failed(db, NOW) == "No successful backup recorded"
    beat(db, "backup", "backup", ago(hours=27))
    assert health.backup_failed(db, NOW) == "No successful backup for 1 d 3 h"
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
    assert health.review_backlog(db, NOW) == "2 reviews waiting, the oldest for 1 d 6 h"
    old.status, old.verdict, old.reviewed_at = "done", "correct", NOW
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
    assert sent(tg) == [evaluate.firing_text("t_rule", "low", "3 things wrong", now)]

    fake_rule["summary"] = "4 things wrong"
    evaluate.evaluate_one(db, "t_rule")
    assert len(sent(tg)) == 1 and alert.summary == "4 things wrong"  # banner updates
    shift_notified(db, minutes=29)
    evaluate.evaluate_one(db, "t_rule")
    assert len(sent(tg)) == 1
    shift_notified(db, minutes=1)
    evaluate.evaluate_one(db, "t_rule")
    assert sent(tg)[1].startswith("[LOW] t_rule: 4 things wrong.")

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
    assert [m.split(":")[0] for m in sent(tg)] == ["[LOW] t_rule"] + ["[RESOLVED] t_rule"] * 2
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
    assert message.startswith("[LOW] t_rule: on.")


def test_evaluate_alerts_runs_every_rule(restored, tg, caplog):
    evaluate.evaluate_alerts()
    assert "alert rule" not in caplog.text
    keys = {message.split("] ")[1].split(":")[0] for message in sent(tg)}
    with transaction() as session:
        firing = set(session.scalars(select(Alert.key).where(Alert.status == "firing")))
    assert keys <= firing <= set(health.RULES)


def test_watchdog_detects_a_stale_beat_and_its_recovery(restored, tg):
    with transaction() as session:
        session.execute(delete(Heartbeat))
        session.execute(delete(Alert))
        beat(session, "beat", "beat", func.now() - timedelta(minutes=5))
        beat(session, "worker", "w1", func.now())
    dog = watchdog.Watchdog()
    dog.check()
    [message] = [m for m in sent(tg) if "beat_down" in m]
    assert message.startswith("[HIGH] beat_down: 1 of 1 beat heartbeats silent, the oldest for 5")
    assert not [m for m in sent(tg) if "worker_down" in m]
    with transaction() as session:
        assert session.get(Alert, "beat_down").status == "firing"
        # The watchdog's own heartbeat (design §17.2).
        assert session.get(Heartbeat, ("dashboard", "watchdog")) is not None
        session.execute(
            update(Heartbeat).where(Heartbeat.component == "beat").values(at=func.now())
        )
    dog.check()
    assert [m for m in sent(tg) if m.startswith("[RESOLVED] beat_down")]
    assert dog.db_down_since is None
