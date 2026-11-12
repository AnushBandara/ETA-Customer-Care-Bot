"""Evaluate the alert rules, keep the `alerts` table current, and notify Telegram (design §17.3).

A firing alert notifies when it starts, again every `alert_repeat_minutes` (default 30, set on
the Settings page) while it fires, and once when it clears. The dashboard shows firing rows as
a banner. Each rule runs in its own transaction with its row locked, so the beat task and the
watchdog never notify twice. The texts are in app.alerts.wording.
"""

import logging
from collections.abc import Iterable
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.alerts import telegram
from app.alerts.health import RULES
from app.alerts.wording import firing_text, resolved_text
from app.db.models.system import Alert
from app.db.session import transaction
from app.db.settings import get_int_setting
from app.jobs.celery_app import app

log = logging.getLogger(__name__)

DEFAULT_REPEAT = 30  # minutes
REPEAT = timedelta(minutes=DEFAULT_REPEAT)  # for the watchdog, which cannot read the database


def repeat_every(session: Session) -> timedelta:
    return timedelta(
        minutes=max(1, get_int_setting(session, "alert_repeat_minutes", DEFAULT_REPEAT))
    )


def notify(text: str) -> bool:
    """False when Telegram is configured but did not take the message, so the caller tries
    again on its next run. Without Telegram (development) there is nothing to deliver."""
    try:
        telegram.send(text)
    except telegram.TelegramError as exc:
        log.warning("alert notification failed: %s", exc)
        return False
    return True


def evaluate(keys: Iterable[str] = RULES) -> None:
    for key in keys:
        try:
            with transaction() as session:
                evaluate_one(session, key)
        except Exception:
            # One broken rule must not stop the others.
            log.exception("alert rule %s failed", key)


def evaluate_one(session: Session, key: str) -> None:
    severity, rule = RULES[key]
    now = session.scalar(select(func.now()))
    summary = rule(session, now)
    alert = session.get(Alert, key, with_for_update=True)
    if summary is None:
        if alert is None:
            return
        if alert.status == "firing":
            alert.status = "resolved"  # the banner clears at once
        # On a resolved row, last_notified_at set means staff were told it fired and the
        # resolved notice is still owed. An alert nobody heard about resolves quietly.
        if alert.last_notified_at is not None and notify(resolved_text(key, alert.first_at, now)):
            alert.last_notified_at = None
        return
    if alert is None:
        values = {"key": key, "status": "resolved", "summary": summary, "first_at": now}
        session.execute(insert(Alert).values(**values).on_conflict_do_nothing())
        alert = session.get(Alert, key, with_for_update=True)
    if alert.status != "firing":
        alert.status, alert.first_at, alert.last_notified_at = "firing", now, None
    alert.summary = summary
    repeat = repeat_every(session)
    reminder = alert.last_notified_at is not None
    if (not reminder or now - alert.last_notified_at >= repeat) and notify(
        firing_text(key, severity, summary, alert.first_at, now, repeat, reminder)
    ):
        alert.last_notified_at = now


@app.task(ignore_result=True)
def evaluate_alerts() -> None:
    """Beat task, every minute. The watchdog covers a dead beat (design §17.4)."""
    evaluate()
