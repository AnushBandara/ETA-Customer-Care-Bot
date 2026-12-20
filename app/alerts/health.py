"""The alert rules of design §17.3. Each rule returns a summary while it fires, or None.

Summaries hold only counts, ages, and codes, never customer data: they go to Telegram.
"""

from collections.abc import Callable
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.alerts.wording import BLOCKER_WORDS
from app.budget.blockers import active_blockers
from app.budget.periods import current_period, spent
from app.config import get_settings
from app.db.models.conversations import Event
from app.db.models.decisions import OutboundMessage, ReviewItem
from app.db.models.handoffs import ContactLabel
from app.db.models.jobs import Job
from app.db.models.pages import Page
from app.db.models.system import Heartbeat
from app.db.settings import get_int_setting, get_setting, reply_deadline
from app.display import age, local

STALE = timedelta(minutes=2)  # a heartbeat older than this is down
DEFAULT_SILENT = 30  # minutes without a Facebook message in active hours; a setting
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
    silent = timedelta(
        minutes=max(1, get_int_setting(session, "webhook_silent_minutes", DEFAULT_SILENT))
    )
    if now - max(filter(None, (last, opened))) < silent:
        return None
    if last is None:
        return "Facebook has not sent any message yet."
    return f"No message from Facebook since {local(last)} ({age(now - last)} ago)."


def _silent(session: Session, now: datetime, component: str, name: str) -> str | None:
    """`component` is the heartbeat's name in the database, `name` what staff call it."""
    beats = session.scalars(select(Heartbeat.at).where(Heartbeat.component == component)).all()
    if not beats:
        return f"No {name} has reported in yet."
    stale = [now - at for at in beats if now - at > STALE]
    if not stale:
        return None
    return (
        f"{len(stale)} of {len(beats)} {name} program{'' if len(beats) == 1 else 's'} "
        f"{'has' if len(stale) == 1 else 'have'} stopped reporting, "
        f"the longest for {age(max(stale))}."
    )


def worker_down(session: Session, now: datetime) -> str | None:
    return _silent(session, now, "worker", "worker")


def beat_down(session: Session, now: datetime) -> str | None:
    return _silent(session, now, "beat", "scheduler")


def fbweb_down(session: Session, now: datetime) -> str | None:
    """A browser Page in use whose bridge stopped reporting (design §33). Page names only."""
    rows = session.execute(
        select(Page.name, Heartbeat.at)
        .outerjoin(Heartbeat, (Heartbeat.component == "fbweb") & (Heartbeat.instance == Page.id))
        .where(Page.channel == "fbweb", Page.status == "active", Page.fbweb_mode != "off")
        .order_by(Page.name)
    ).all()
    down = [name for name, at in rows if at is None or now - at > STALE]
    if not down:
        return None
    return f"The Facebook browser stopped reporting for {', '.join(down)}."


def queue_stuck(session: Session, now: datetime) -> str | None:
    oldest = session.scalar(
        select(func.min(Job.due_at)).where(
            Job.status == "pending", Job.kind.in_(("decide", "send")), Job.due_at <= now
        )
    )
    if oldest is None or now - oldest <= reply_deadline(session):
        return None
    return f"The oldest reply has been waiting {age(now - oldest)}."


def blocker_active(session: Session, now: datetime) -> str | None:
    """Why automation is stopped, and where: "an admin paused it (Shop LK)". A Page name is
    not customer data (§26.7)."""
    blockers = active_blockers(session)
    if not blockers:
        return None
    names = dict(session.execute(select(Page.id, Page.name)).all())
    reasons = dict.fromkeys(  # by kind, as before Pages, without repeats
        BLOCKER_WORDS.get(b.kind, b.kind)
        + (f" ({names.get(b.page_id, b.page_id)})" if b.page_id else "")
        for b in sorted(blockers, key=lambda b: (b.kind, b.page_id or ""))
    )
    return f"Reason: {', '.join(reasons)}."


def send_failures(session: Session, now: datetime) -> str | None:
    at = func.coalesce(OutboundMessage.dispatched_at, OutboundMessage.authorized_at)
    count = session.scalar(
        select(func.count()).where(
            OutboundMessage.status.in_(("failed", "uncertain")), at > now - SEND_WINDOW
        )
    )
    if count < SEND_FAILURES:
        return None
    return f"{count} replies failed or were not confirmed in the last {age(SEND_WINDOW)}."


def label_permission(session: Session, now: datetime) -> str | None:
    count = session.scalar(
        select(func.count()).where(ContactLabel.sync_status == "failed_permission")
    )
    if not count:
        return None
    plural = "" if count == 1 else "s"
    return f"{count} customer label{plural} could not be set because a permission is missing."


def budget_near_cap(session: Session, now: datetime) -> str | None:
    """Pages whose own budget is nearly used (BUD-08)."""
    near = get_int_setting(session, "near_cap_warning_percent", DEFAULT_NEAR_CAP)
    full_pages = []
    for page in session.scalars(select(Page).where(Page.status == "active").order_by(Page.name)):
        period = current_period(session, page.id)
        if period.cap_micro <= 0:
            continue  # no cap is the NO_CAP blocker's alert
        used = spent(period) + period.reserved_micro
        if used * 100 >= period.cap_micro * near:
            full_pages.append(f"{page.name} {used * 100 // period.cap_micro}%")
    if not full_pages:
        return None
    return f"The AI budget is nearly used: {', '.join(full_pages)} (warning at {near}%)."


def backup_failed(session: Session, now: datetime) -> str | None:
    last = session.scalar(select(func.max(Heartbeat.at)).where(Heartbeat.component == "backup"))
    if last is None:
        return "No backup has finished yet."
    return f"The last good backup was {age(now - last)} ago." if now - last > BACKUP_MAX else None


def review_backlog(session: Session, now: datetime) -> str | None:
    count, oldest = session.execute(
        select(func.count(), func.min(ReviewItem.created_at)).where(ReviewItem.status == "open")
    ).one()
    if oldest is None or now - oldest <= REVIEW_MAX:
        return None
    waiting = "1 reply is" if count == 1 else f"{count} replies are"
    return f"{waiting} waiting for review, the oldest for {age(now - oldest)}."


Rule = Callable[[Session, datetime], str | None]
RULES: dict[str, tuple[str, Rule]] = {
    "webhook_silent": ("high", webhook_silent),
    "worker_down": ("high", worker_down),
    "beat_down": ("high", beat_down),
    "fbweb_down": ("high", fbweb_down),
    "queue_stuck": ("high", queue_stuck),
    "blocker_active": ("high", blocker_active),
    "send_failures": ("medium", send_failures),
    "label_permission": ("medium", label_permission),
    "budget_near_cap": ("medium", budget_near_cap),
    "backup_failed": ("medium", backup_failed),
    "review_backlog": ("low", review_backlog),
}
