"""Jinja2 with autoescaping always on: customer text, names, and message text are never
marked safe (design §16.1). Filters show money in USD and times in Asia/Colombo."""

from decimal import Decimal
from pathlib import Path

from fastapi.templating import Jinja2Templates
from jinja2 import Environment, FileSystemLoader

from app.config import get_settings
from app.display import age, local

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


templates = Jinja2Templates(
    env=Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=True)
)
templates.env.globals["htmx"] = HTMX
templates.env.globals["tz_name"] = get_settings().tz_display
templates.env.filters.update(usd=usd, local=local, age=age)
