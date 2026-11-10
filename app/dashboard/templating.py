"""Jinja2 with autoescaping always on: customer text, names, and message text are never
marked safe (design §16.1)."""

from pathlib import Path

from fastapi.templating import Jinja2Templates
from jinja2 import Environment, FileSystemLoader

HERE = Path(__file__).parent
STATIC = HERE / "static"
HTMX = "htmx-2.0.4.min.js"  # vendored; no CDN at run time (CSP script-src 'self')

templates = Jinja2Templates(
    env=Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=True)
)
templates.env.globals["htmx"] = HTMX
