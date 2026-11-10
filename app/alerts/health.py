"""The alert rules of design §17.3. Each rule returns a summary while it fires, or None.

Summaries hold only counts, ages, and codes, never customer data: they go to Telegram.
"""

from collections.abc import Callable
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.budget.blockers import active_blockers
from app.budget.periods import current_period, spent
from app.config import get_settings
from app.db.models.conversations import Event
from app.db.models.decisions import OutboundMessage, ReviewItem
from app.db.models.handoffs import ContactLabel
from app.db.models.jobs import Job
from app.db.models.system import Heartbeat
from app.db.settings import get_int_setting, get_setting, reply_deadline
from app.display import age

STALE = timedelta(minutes=2)  # a heartbeat older than this is down
SILENT = timedelta(minutes=30)
SEND_WINDOW = timedelta(minutes=15)
SEND_FAILURES = 5
BACKUP_MAX = timedelta(hours=26)
REVIEW_MAX = timedelta(hours=24)
DEFAULT_HOURS = {"start": "08:00", "end": "23:00"}
DEFAULT_NEAR_CAP = 80  # percent [BUD-02]


def window_start(local: datetime, start: str, end: str) -> datetime | None:
    """When the active-hours window that contains `local` opened, or None outside it.
    An end before the start runs past midnight; equal times mean all day."""
    s, e = time.fromisoformat(start), time.fromisoformat(end)
    opened = local.replace(hour=s.hour, minute=s.minute, second=0, microsecond=0)
    now = local.time()
    if s < e:
        return opened if s <= now < e else None
    if now >= s:
        return opened
    return opened - timedelta(days=1) if now < e or s == e else None


def webhook_silent(session: Session, now: datetime) -> str | None:
    hours = get_setting(session, "active_hours") or DEFAULT_HOURS
    tz = ZoneInfo(hours.get("tz") or get_settings().tz_display)
    opened = window_start(now.astimezone(tz), hours["start"], hours["end"])
    if opened is None:
        return None
    # The newest row by primary key: one index lookup, not a scan of every event.
    last = session.scalar(select(Event.received_at).order_by(Event.id.desc()).limit(1))
    # Silence counts from the later of the last event and the start of active hours.
    if now - max(filter(None, (last, opened))) < SILENT:
        return None
    return f"No webhook event for {age(now - last)}" if last else "No webhook event yet"


def _silent(session: Session, now: datetime, component: str) -> str | None:
    beats = session.scalars(select(Heartbeat.at).where(Heartbeat.component == component)).all()
    if not beats:
        return f"No {component} heartbeat recorded"
    stale = [now - at for at in beats if now - at > STALE]
    if not stale:
        return None
    return (
        f"{len(stale)} of {len(beats)} {component} heartbeats silent, "
        f"the oldest for {age(max(stale))}"
    )


def worker_down(session: Session, now: datetime) -> str | None:
    return _silent(session, now, "worker")


def beat_down(session: Session, now: datetime) -> str | None:
    return _silent(session, now, "beat")


def queue_stuck(session: Session, now: datetime) -> str | None:
    oldest = session.scalar(
        select(func.min(Job.due_at)).where(
            Job.status == "pending", Job.kind.in_(("decide", "send")), Job.due_at <= now
        )
    )
    if oldest is None or now - oldest <= reply_deadline(session):
        return None
    return f"Oldest pending reply job waiting {age(now - oldest)}"


def blocker_active(session: Session, now: datetime) -> str | None:
    kinds = sorted({b.kind for b in active_blockers(session)})
    return f"Automated replies stopped: {', '.join(kinds)}" if kinds else None


def send_failures(session: Session, now: datetime) -> str | None:
    at = func.coalesce(OutboundMessage.dispatched_at, OutboundMessage.authorized_at)
    count = session.scalar(
        select(func.count()).where(
            OutboundMessage.status.in_(("failed", "uncertain")), at > now - SEND_WINDOW
        )
    )
    if count < SEND_FAILURES:
        return None
    return f"{count} failed or uncertain sends in {age(SEND_WINDOW)}"


def label_permission(session: Session, now: datetime) -> str | None:
    count = session.scalar(
        select(func.count()).where(ContactLabel.sync_status == "failed_permission")
    )
    return f"{count} labels failed for lack of permission" if count else None


def budget_near_cap(session: Session, now: datetime) -> str | None:
    period = current_period(session)
    if period.cap_micro <= 0:
        return None  # no cap is the NO_CAP blocker's alert
    used = spent(period) + period.reserved_micro
    near = get_int_setting(session, "near_cap_warning_percent", DEFAULT_NEAR_CAP)
    if used * 100 < period.cap_micro * near:
        return None
    return f"Model budget {used * 100 // period.cap_micro}% used (warning at {near}%)"


def backup_failed(session: Session, now: datetime) -> str | None:
    last = session.scalar(select(func.max(Heartbeat.at)).where(Heartbeat.component == "backup"))
    if last is None:
        return "No successful backup recorded"
    return f"No successful backup for {age(now - last)}" if now - last > BACKUP_MAX else None


def review_backlog(session: Session, now: datetime) -> str | None:
    count, oldest = session.execute(
        select(func.count(), func.min(ReviewItem.created_at)).where(ReviewItem.status == "open")
    ).one()
    if oldest is None or now - oldest <= REVIEW_MAX:
        return None
    return f"{count} reviews waiting, the oldest for {age(now - oldest)}"


Rule = Callable[[Session, datetime], str | None]
RULES: dict[str, tuple[str, Rule]] = {
    "webhook_silent": ("high", webhook_silent),
    "worker_down": ("high", worker_down),
    "beat_down": ("high", beat_down),
    "queue_stuck": ("high", queue_stuck),
    "blocker_active": ("high", blocker_active),
    "send_failures": ("medium", send_failures),
    "label_permission": ("medium", label_permission),
    "budget_near_cap": ("medium", budget_near_cap),
    "backup_failed": ("medium", backup_failed),
    "review_backlog": ("low", review_backlog),
}
