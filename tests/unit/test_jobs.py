"""Job system pieces that need no database or broker (design §8). The SQL and real
workers are covered in tests/integration/test_claims.py and test_jobs_worker.py.
"""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from celery.beat import PersistentScheduler
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.jobs import celery_app, locks, sweeper, tasks
from app.jobs.claims import ClaimLost, _short

# --- configuration ------------------------------------------------------------------------


def test_celery_config_matches_design():
    conf = celery_app.app.conf
    expected = {
        "task_acks_late": True,
        "task_reject_on_worker_lost": True,
        "worker_prefetch_multiplier": 1,
        "task_ignore_result": True,
        "result_backend": None,
        "task_time_limit": 60,
        "task_soft_time_limit": 45,
        "broker_transport_options": {"visibility_timeout": 3600},
        "broker_connection_retry_on_startup": True,
        "task_default_queue": "maintenance",
        "worker_hijack_root_logger": False,
        "timezone": "UTC",
    }
    assert {key: conf[key] for key in expected} == expected
    assert conf.broker_url.startswith("redis://")
    assert conf.task_time_limit < conf.broker_transport_options["visibility_timeout"]


def test_each_queue_has_its_own_routing_key():
    queues = celery_app.app.conf.task_queues
    assert [q.name for q in queues] == ["inbound", "send", "labels", "profile", "maintenance"]
    assert all(q.routing_key == q.name and q.exchange.name == q.name for q in queues)


def test_beat_schedule():
    schedule = celery_app.app.conf.beat_schedule
    assert schedule["sweep_jobs"]["task"] == "app.jobs.sweeper.sweep_jobs"
    assert schedule["sweep_jobs"]["schedule"] == 10.0
    assert schedule["sweep_jobs"]["options"]["queue"] == "maintenance"
    # Heartbeats come from the processes themselves, not from the schedule.
    assert set(schedule) == {
        "sweep_jobs",
        "resolve_dispatching_sends",
        "reconcile_labels",
        "refresh_profiles",
        "budget_period_rollover",
        "resolve_stuck_model_turns",
        "evaluate_alerts",
        "backup_database",
        "purge_expired",
    }
    for key, utc in (("backup_database", 20), ("purge_expired", 22)):  # 02:00 and 04:00 Colombo
        entry = schedule[key]
        assert entry["task"] == f"app.ops.{key.split('_')[0]}.{key}"
        assert (entry["schedule"].hour, entry["schedule"].minute) == ({utc}, {30})
        assert entry["options"]["queue"] == "maintenance"
    alerts = schedule["evaluate_alerts"]
    assert alerts["task"] == "app.alerts.evaluate.evaluate_alerts"
    assert (alerts["schedule"], alerts["options"]["queue"]) == (60.0, "maintenance")
    stuck = schedule["resolve_stuck_model_turns"]
    assert stuck["task"] == "app.routing.decide.resolve_stuck_model_turns"
    assert (stuck["schedule"], stuck["options"]["queue"]) == (60.0, "maintenance")
    rollover = schedule["budget_period_rollover"]
    assert rollover["task"] == "app.budget.periods.budget_period_rollover"
    assert (rollover["schedule"], rollover["options"]["queue"]) == (300.0, "maintenance")
    labels = schedule["reconcile_labels"]
    assert (labels["schedule"], labels["options"]["queue"]) == (60.0, "labels")
    resolve = schedule["resolve_dispatching_sends"]
    assert (resolve["schedule"], resolve["options"]["queue"]) == (30.0, "maintenance")
    refresh = schedule["refresh_profiles"]
    assert refresh["options"]["queue"] == "profile"
    assert (refresh["schedule"].hour, refresh["schedule"].minute) == ({21}, {30})


def test_tasks_registered():
    names = set(celery_app.app.tasks)
    expected = {"app.jobs.tasks.run_job", sweeper.sweep_jobs.name}
    assert sweeper.sweep_jobs.name == "app.jobs.sweeper.sweep_jobs"
    assert expected <= names
    assert tasks.run_job.acks_late and tasks.run_job.reject_on_worker_lost
    assert not getattr(tasks.run_job, "autoretry_for", ())  # Celery's own retry is never used


def test_fork_hook_disposes_inherited_pool(monkeypatch):
    disposed = []
    engine = SimpleNamespace(dispose=lambda close: disposed.append(close))
    monkeypatch.setattr("app.db.session.get_engine", lambda: engine)
    celery_app._fresh_engine_after_fork()
    assert disposed == [False]


# --- beat heartbeat -----------------------------------------------------------------------


@pytest.fixture
def scheduler(monkeypatch):
    beats = []
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(celery_app, "record_heartbeat", lambda *args: beats.append(args))
    monkeypatch.setattr(celery_app.time, "monotonic", lambda: clock.now)
    instance = celery_app.BeatScheduler.__new__(celery_app.BeatScheduler)
    return instance, beats, clock


def test_beat_heartbeat_at_most_every_30_seconds(scheduler):
    instance, beats, clock = scheduler
    instance.beat_heartbeat()
    clock.now += 29
    instance.beat_heartbeat()
    assert beats == [("beat", "beat")]
    clock.now += 1
    instance.beat_heartbeat()
    assert len(beats) == 2


def test_beat_heartbeat_failure_is_logged_and_retried_later(scheduler, monkeypatch, caplog):
    instance, beats, clock = scheduler

    def down(*_):
        raise ConnectionError("database down")

    monkeypatch.setattr(celery_app, "record_heartbeat", down)
    instance.beat_heartbeat()
    assert "beat heartbeat failed" in caplog.text
    monkeypatch.setattr(celery_app, "record_heartbeat", lambda *args: beats.append(args))
    instance.beat_heartbeat()  # not on every tick while the database is down
    assert beats == []
    clock.now += 30
    instance.beat_heartbeat()
    assert beats == [("beat", "beat")]


# --- worker heartbeat ---------------------------------------------------------------------


class FakeTimer:
    def __init__(self):
        self.calls = []
        self.cancelled = False

    def call_repeatedly(self, seconds, fun, args, priority):
        self.calls.append((seconds, fun, args, priority))
        return self

    def cancel(self):
        self.cancelled = True


def test_worker_heartbeat_step(monkeypatch):
    beats = []
    monkeypatch.setattr(celery_app, "record_heartbeat", lambda *args: beats.append(args))
    timer = FakeTimer()
    worker = SimpleNamespace(hostname="fast@host", timer=timer)
    step = celery_app.WorkerHeartbeat(worker)

    step.start(worker)
    assert beats == [("worker", "fast@host")]  # at once, then on the timer
    ((seconds, fun, args, _),) = timer.calls
    assert seconds == 30.0
    fun(*args)
    assert beats == [("worker", "fast@host")] * 2

    step.stop(worker)
    assert timer.cancelled and step.tref is None
    step.stop(worker)  # stopping twice is fine


def test_worker_heartbeat_step_is_registered():
    assert celery_app.WorkerHeartbeat in celery_app.app.steps["worker"]


def test_tick_records_heartbeat_then_schedules(scheduler, monkeypatch):
    instance, beats, _ = scheduler
    monkeypatch.setattr(PersistentScheduler, "tick", lambda self, *a, **k: 7.5)
    assert instance.tick() == 7.5
    assert beats == [("beat", "beat")]


# --- run_job ------------------------------------------------------------------------------


@pytest.fixture
def run(monkeypatch):
    """run_job with claim, transaction, fail, and retry_later replaced by recorders."""
    log = []
    job = SimpleNamespace(id=9, kind="decide", queue="inbound", attempts=1)

    @contextmanager
    def fake_transaction():
        yield "session"

    monkeypatch.setattr(tasks, "claim", lambda job_id: job if job_id == 9 else None)
    monkeypatch.setattr(tasks, "transaction", fake_transaction)
    monkeypatch.setattr(tasks, "fail", lambda s, j, err: log.append(("fail", err)))
    monkeypatch.setattr(
        tasks, "retry_later", lambda s, j, delay, err: log.append(("retry", delay, err))
    )
    return job, log


def test_run_job_skips_unclaimable_job(run, monkeypatch):
    called, early = [], []
    monkeypatch.setitem(tasks.HANDLERS, "decide", called.append)
    monkeypatch.setattr(tasks, "_republish_if_early", early.append)  # integration-tested
    tasks.run_job(8)
    assert called == [] and early == [8]


def test_run_job_calls_handler(run, monkeypatch):
    job, log = run
    called = []
    monkeypatch.setitem(tasks.HANDLERS, "decide", called.append)
    tasks.run_job(9)
    assert called == [job] and log == []


def test_run_job_without_handler_fails(run, monkeypatch):
    _, log = run
    monkeypatch.delitem(tasks.HANDLERS, "decide", raising=False)
    tasks.run_job(9)
    assert log == [("fail", "no handler for kind decide")]


def test_unexpected_error_retries_with_backoff_and_hides_message(run, monkeypatch, caplog):
    job, log = run

    def boom(_):
        raise KeyError("private customer text")

    monkeypatch.setitem(tasks.HANDLERS, "decide", boom)
    job.attempts = 3
    tasks.run_job(9)
    assert log == [("retry", 8.0, "KeyError")]
    assert "private" not in caplog.text


def test_unexpected_error_fails_after_max_attempts(run, monkeypatch):
    job, log = run
    monkeypatch.setitem(tasks.HANDLERS, "decide", lambda _: 1 / 0)
    job.attempts = tasks.MAX_ATTEMPTS
    tasks.run_job(9)
    assert log == [("fail", "ZeroDivisionError")]


def test_claim_lost_in_handler_is_logged(run, monkeypatch, caplog):
    _, log = run

    def lost(job):
        raise ClaimLost(job.id)

    monkeypatch.setitem(tasks.HANDLERS, "decide", lost)
    tasks.run_job(9)
    assert log == [] and "claim lost" in caplog.text


def test_claim_lost_while_recording_error_is_logged(run, monkeypatch, caplog):
    def lost(s, job, *_):
        raise ClaimLost(job.id)

    monkeypatch.setitem(tasks.HANDLERS, "decide", lambda _: 1 / 0)
    monkeypatch.setattr(tasks, "retry_later", lost)
    tasks.run_job(9)
    assert "claim lost while recording an error" in caplog.text


def test_backoff_doubles_and_caps():
    assert [tasks.backoff(n) for n in (1, 2, 3, 9)] == [2.0, 4.0, 8.0, 300.0]


# --- publishing ---------------------------------------------------------------------------


def test_publish_sends_job_id_to_queue(monkeypatch):
    sent = []
    monkeypatch.setattr(tasks.run_job, "apply_async", lambda *a, **k: sent.append((a, k)))
    assert tasks.publish(5, "send") is True
    assert tasks.publish(6, "inbound", 2.5) is True
    assert sent == [
        (((5,),), {"queue": "send", "countdown": None}),
        (((6,),), {"queue": "inbound", "countdown": 2.5}),
    ]


def test_publish_failure_is_swallowed(monkeypatch, caplog):
    def down(*_, **__):
        raise ConnectionError("redis down")

    monkeypatch.setattr(tasks.run_job, "apply_async", down)
    assert tasks.publish(5, "send") is False
    assert "sweeper will retry" in caplog.text


def test_publish_after_commit_publishes_on_commit_and_drops_on_rollback(monkeypatch):
    published = []
    monkeypatch.setattr(tasks, "publish", lambda *args: published.append(args))
    with Session(create_engine("sqlite://")) as session:
        session.execute(text("SELECT 1"))
        tasks.publish_after_commit(session, 1, "send", 3)
        session.rollback()
        assert published == []

        session.execute(text("SELECT 1"))
        tasks.publish_after_commit(session, 2, "send")
        tasks.publish_after_commit(session, 3, "labels")
        session.commit()
        assert published == [(2, "send", 0), (3, "labels", 0)]

        session.execute(text("SELECT 1"))
        session.commit()  # nothing left to publish
        tasks.publish_after_commit(session, 4, "send")
        session.commit()
    assert published == [(2, "send", 0), (3, "labels", 0), (4, "send", 0)]


def test_job_claimed_too_often_fails_without_running(run, monkeypatch):
    job, log = run
    called = []
    monkeypatch.setitem(tasks.HANDLERS, "decide", called.append)
    job.attempts = tasks.MAX_ATTEMPTS + 1
    tasks.run_job(9)
    assert called == [] and log == [("fail", "too many attempts")]


# --- lock and helpers ---------------------------------------------------------------------


def test_conversation_lock_uses_two_key_try_lock():
    executed = []

    class FakeSession:
        def execute(self, statement, params):
            executed.append((str(statement), params))
            return SimpleNamespace(scalar=lambda: True)

    assert locks.conversation_lock(FakeSession(), 12) is True
    assert locks.conversation_lock(FakeSession(), 12, wait=True) is True
    assert locks.holds_conversation_lock(FakeSession(), 12) is True
    params = {"ns": 7301, "cid": 12}
    assert executed[:2] == [
        ("SELECT pg_try_advisory_xact_lock(:ns, :cid)", params),
        ("SELECT pg_advisory_xact_lock(:ns, :cid)", params),
    ]
    held, held_params = executed[2]
    assert "pg_locks" in held and "objsubid = 2" in held and held_params == params


def test_short_error():
    assert _short(None) is None
    assert _short("e" * 501) == "e" * 500
