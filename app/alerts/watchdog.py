"""The dashboard's watchdog (design §17.4). Beat schedules `evaluate_alerts`, so it cannot
report a dead beat. Every 60 s this loop, in the dashboard process, records its own heartbeat
and evaluates the heartbeat and queue rules itself. A stuck queue also shows a dead Redis.
When the database is unreachable it tells Telegram directly, keeping its state in memory.
"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import OperationalError

from app.alerts.evaluate import REPEAT, evaluate, notify
from app.alerts.wording import firing_text, resolved_text
from app.jobs.heartbeats import record_heartbeat

log = logging.getLogger(__name__)

INTERVAL = 60.0
CONFIRM = timedelta(minutes=1)  # the database must fail two checks in a row
WATCHED = ("beat_down", "worker_down", "queue_stuck")


class Watchdog:
    def __init__(self) -> None:
        self.db_down_since: datetime | None = None
        self.db_notified_at: datetime | None = None  # set: staff were told, a resolve is owed

    def check(self, now: datetime | None = None) -> None:
        now = now or datetime.now(UTC)
        try:
            record_heartbeat("dashboard", "watchdog")
        except OperationalError:
            self.database_down(now)
            return
        if self.db_notified_at is None or notify(
            resolved_text("database_down", self.db_down_since, now)
        ):
            self.db_down_since = self.db_notified_at = None
        evaluate(WATCHED)

    def database_down(self, now: datetime) -> None:
        log.warning("watchdog: database unreachable")
        if self.db_down_since is None:
            self.db_down_since = now
        if now - self.db_down_since < CONFIRM:
            return  # one slow connection is not an outage
        if self.db_notified_at is not None and now - self.db_notified_at < REPEAT:
            return
        text = firing_text(
            "database_down", "high", "The dashboard cannot reach the database.",
            self.db_down_since, now, REPEAT, reminder=self.db_notified_at is not None,
        )  # fmt: skip
        if notify(text):
            self.db_notified_at = now


async def run(interval: float = INTERVAL) -> None:
    """Runs until cancelled. Waits first, so a start-up never alerts on stale rows."""
    dog = Watchdog()
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(dog.check)
        except Exception:
            log.exception("watchdog check failed")
