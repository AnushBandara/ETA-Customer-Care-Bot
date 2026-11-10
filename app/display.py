"""Times and durations for people: the dashboard and the Telegram alerts."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.config import get_settings


def local(when: datetime | None, fmt: str = "%Y-%m-%d %H:%M") -> str:
    """A time in the display time zone (Asia/Colombo by default)."""
    if when is None:
        return "—"
    return when.astimezone(ZoneInfo(get_settings().tz_display)).strftime(fmt)


def age(delta: timedelta | None) -> str:
    """A short duration such as '3 d 4 h', '2 h 5 min', or '40 s'."""
    if delta is None:
        return "—"
    seconds = int(delta.total_seconds())
    sign, seconds = ("-", -seconds) if seconds < 0 else ("", seconds)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{sign}{days} d {hours} h"
    if hours:
        return f"{sign}{hours} h {minutes} min"
    if minutes:
        return f"{sign}{minutes} min"
    return f"{sign}{secs} s"
