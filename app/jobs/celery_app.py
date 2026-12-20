"""Celery app: configuration (design §8.3), queues (QUE-01), and beat schedule (§8.6).

Redis carries only job ids. The jobs table in PostgreSQL is the source of truth.
"""

import logging
import time

from celery import Celery, bootsteps
from celery.beat import PersistentScheduler
from celery.schedules import crontab
from celery.signals import setup_logging, worker_process_init
from kombu import Exchange, Queue

from app.config import get_settings
from app.jobs.heartbeats import record_heartbeat

log = logging.getLogger(__name__)

QUEUES = ("inbound", "send", "labels", "profile", "maintenance")
HEARTBEAT_SECONDS = 30.0

app = Celery(
    "eta",
    broker=get_settings().redis_dsn,
    # Every module that registers a handler, so spawned and forked workers all have them.
    include=[
        "app.jobs.tasks",
        "app.jobs.sweeper",
        "app.budget.blockers",
        "app.budget.periods",
        "app.routing.decide",
        "app.routing.shadow",
        "app.handoff.labels",
        "app.sending.dispatch",
        "app.sending.media_upload",
        "app.sending.profile",
        "app.sending.reconcile",
        "app.telegram.read",
        "app.alerts.evaluate",
        "app.ops.backup",
        "app.ops.purge",
    ],
)
app.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_ignore_result=True,
    result_backend=None,
    task_time_limit=60,
    task_soft_time_limit=45,
    broker_transport_options={"visibility_timeout": 3600},
    broker_connection_retry_on_startup=True,
    task_default_queue="maintenance",
    # Each queue gets its own exchange and routing key. Without them, every queue binds to
    # the default ("maintenance") key and a message for one queue reaches all five.
    task_queues=[Queue(name, Exchange(name), routing_key=name) for name in QUEUES],
    worker_hijack_root_logger=False,
    timezone="UTC",
    beat_scheduler="app.jobs.celery_app:BeatScheduler",
    beat_schedule={
        "sweep_jobs": {
            "task": "app.jobs.sweeper.sweep_jobs",
            "schedule": 10.0,
            "options": {"queue": "maintenance", "expires": 10},
        },
        "resolve_dispatching_sends": {
            "task": "app.sending.reconcile.resolve_dispatching_sends",
            "schedule": 30.0,
            "options": {"queue": "maintenance", "expires": 30},
        },
        "resolve_stuck_model_turns": {
            "task": "app.routing.decide.resolve_stuck_model_turns",
            "schedule": 60.0,
            "options": {"queue": "maintenance", "expires": 60},
        },
        "reconcile_labels": {
            "task": "app.handoff.labels.reconcile_labels",
            "schedule": 60.0,
            "options": {"queue": "labels", "expires": 60},
        },
        "budget_period_rollover": {
            "task": "app.budget.periods.budget_period_rollover",
            "schedule": 300.0,
            "options": {"queue": "maintenance", "expires": 300},
        },
        "evaluate_alerts": {
            "task": "app.alerts.evaluate.evaluate_alerts",
            "schedule": 60.0,
            "options": {"queue": "maintenance", "expires": 60},
        },
        "refresh_profiles": {
            "task": "app.sending.profile.refresh_profiles",
            "schedule": crontab(hour=21, minute=30),  # 03:00 Asia/Colombo (UTC+05:30)
            "options": {"queue": "profile"},
        },
        "backup_database": {
            "task": "app.ops.backup.backup_database",
            "schedule": crontab(hour=20, minute=30),  # 02:00 Asia/Colombo
            "options": {"queue": "maintenance"},
        },
        "purge_expired": {
            "task": "app.ops.purge.purge_expired",
            "schedule": crontab(hour=22, minute=30),  # 04:00 Asia/Colombo
            "options": {"queue": "maintenance"},
        },
    },
)


def _heartbeat(component: str, instance: str) -> None:
    try:
        record_heartbeat(component, instance)
    except Exception:
        # The database may be down. Keep running; the watchdog alerts (design §17.4).
        log.warning("%s heartbeat failed", component, exc_info=True)


class WorkerHeartbeat(bootsteps.StartStopStep):
    """Each worker records its own heartbeat on a timer in its main process (design §17.2).

    A timer, not a queued task: a queue backlog must not make a live worker look dead.
    """

    requires = {"celery.worker.components:Timer"}

    def __init__(self, worker, **kwargs):
        super().__init__(worker, **kwargs)
        self.tref = None

    def start(self, worker) -> None:
        _heartbeat("worker", worker.hostname)
        self.tref = worker.timer.call_repeatedly(
            HEARTBEAT_SECONDS, _heartbeat, ("worker", worker.hostname), priority=10
        )

    def stop(self, worker) -> None:
        if self.tref:
            self.tref.cancel()
            self.tref = None


app.steps["worker"].add(WorkerHeartbeat)


class BeatScheduler(PersistentScheduler):
    """Beat writes its own heartbeat on its tick, so a dead worker never looks like a dead beat."""

    _last_heartbeat = float("-inf")

    def tick(self, *args, **kwargs):
        self.beat_heartbeat()
        return super().tick(*args, **kwargs)

    def beat_heartbeat(self) -> None:
        now = time.monotonic()
        if now - self._last_heartbeat < HEARTBEAT_SECONDS:
            return
        self._last_heartbeat = now
        _heartbeat("beat", "beat")


@setup_logging.connect
def _json_logs(**_) -> None:
    """Workers and beat log JSON through app.logging. Connecting here stops Celery from
    setting up its own logging (design §17.1)."""
    from app import logging as app_logging

    app_logging.configure()


@worker_process_init.connect
def _fresh_engine_after_fork(**_) -> None:
    """A prefork child must not reuse connections its parent opened."""
    from app.db.session import get_engine

    get_engine().dispose(close=False)
