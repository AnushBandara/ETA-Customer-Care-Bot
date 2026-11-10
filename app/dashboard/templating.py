"""Jinja2 with autoescaping always on: customer text, names, and message text are never
marked safe (design §16.1). Filters show money in USD and times in Asia/Colombo."""

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.templating import Jinja2Templates
from jinja2 import Environment, FileSystemLoader

from app.config import get_settings

HERE = Path(__file__).parent
STATIC = HERE / "static"
HTMX = "htmx-2.0.4.min.js"  # vendored; no CDN at run time (CSP script-src 'self')


def usd(micro: int | None) -> str:
    """Micro-USD as dollars. Below one dollar, six decimals, so $0.002175 never reads as
    $0.00 (BUD-02)."""
    if micro is None:
        return "—"
    amount = Decimal(micro) / 1_000_000
    return f"${amount:,.2f}" if abs(amount) >= 1 else f"${amount:.6f}"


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


templates = Jinja2Templates(
    env=Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=True)
)
templates.env.globals["htmx"] = HTMX
templates.env.globals["tz_name"] = get_settings().tz_display
templates.env.filters.update(usd=usd, local=local, age=age)
