"""Celery app: configuration (design §8.3), queues (QUE-01), and beat schedule (§8.6).

Redis carries only job ids. The jobs table in PostgreSQL is the source of truth.
"""

import logging
import time

from celery import Celery
from celery.beat import PersistentScheduler
from celery.signals import worker_process_init
from kombu import Exchange, Queue

from app.config import get_settings
from app.jobs.heartbeats import record_heartbeat

log = logging.getLogger(__name__)

QUEUES = ("inbound", "send", "labels", "profile", "maintenance")
HEARTBEAT_SECONDS = 30.0

app = Celery(
    "eta",
    broker=get_settings().redis_dsn,
    include=["app.jobs.tasks", "app.jobs.sweeper"],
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
        # One per queue, so every worker records its own heartbeat whatever queues it serves.
        **{
            f"heartbeat_{queue}": {
                "task": "app.jobs.tasks.heartbeat",
                "schedule": HEARTBEAT_SECONDS,
                "options": {"queue": queue, "expires": HEARTBEAT_SECONDS},
            }
            for queue in QUEUES
        },
    },
)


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
        try:
            record_heartbeat("beat", "beat")
            self._last_heartbeat = now
        except Exception:
            # The database may be down. Beat keeps scheduling; the watchdog alerts (§17.4).
            log.warning("beat heartbeat failed", exc_info=True)


@worker_process_init.connect
def _fresh_engine_after_fork(**_) -> None:
    """A prefork child must not reuse connections its parent opened."""
    from app.db.session import get_engine

    get_engine().dispose(close=False)
