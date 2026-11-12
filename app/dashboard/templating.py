"""Jinja2 with autoescaping always on: customer text, names, and message text are never
marked safe (design §16.1). Filters show money in USD and times in Asia/Colombo."""

import hashlib
from decimal import Decimal
from functools import cache
from pathlib import Path

from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import Environment, FileSystemLoader

from app.alerts.wording import BLOCKER_WORDS, title_of
from app.config import get_settings
from app.display import age, local

HERE = Path(__file__).parent
STATIC = HERE / "static"
HTMX = "htmx-2.0.4.min.js"  # vendored; no CDN at run time (CSP script-src 'self')


class Static(StaticFiles):
    """Files asked for with a `?v=` version never change under that URL (see `asset`), so
    browsers keep them for a year and skip the check on every page."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304) and b"v=" in scope.get("query_string", b""):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


@cache
def asset(name: str) -> str:
    """The URL of a static file with a version from its content: a changed file gets a new
    URL, so an upgrade never leaves staff with the old look next to the new pages."""
    digest = hashlib.sha256((STATIC / name).read_bytes()).hexdigest()[:10]
    return f"/static/{name}?v={digest}"


def blocker_words(kinds) -> str:
    """Why automation is stopped, in words: 'the AI budget is used up, an admin paused it'."""
    return ", ".join(BLOCKER_WORDS.get(kind, kind) for kind in kinds)


def usd(micro: int | None) -> str:
    """Micro-USD as dollars. Below one dollar, six decimals, so $0.002175 never reads as
    $0.00 (BUD-02)."""
    if micro is None:
        return "—"
    amount = Decimal(micro) / 1_000_000
    return f"${amount:,.2f}" if abs(amount) >= 1 else f"${amount:.6f}"


templates = Jinja2Templates(
    env=Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=True)
)
templates.env.globals["htmx"] = HTMX
templates.env.globals["asset"] = asset
templates.env.globals["tz_name"] = get_settings().tz_display
templates.env.globals["alert_title"] = title_of  # banners show words, not alert keys
templates.env.filters["blocker_words"] = blocker_words
templates.env.filters.update(usd=usd, local=local, age=age)
