"""JSON logs on stdout for every process, scrubbed of customer data and secrets (design §17.1).

The code logs through the standard library (`logging.getLogger(__name__)`). `configure()`
sends every record through structlog's formatter, so all lines are JSON and pass `scrub` last.
"""

import logging
import re
import sys
from typing import IO

import structlog

# Keys that may carry customer data or secrets. Dropped whatever their value.
DROP = frozenset(
    {"text", "name", "first_name", "payload", "token", "authorization", "body", "prompt", "url"}
)
REDACTED = "[redacted]"
_SECRET = re.compile(
    r"(?i)(?:access_token=|bearer\s+|bot\d+:)[^\s&'\"]+"  # tokens in URLs and headers
    r"|(?<![\w-])[A-Za-z0-9_-]{32,}(?![\w-])"  # long opaque strings: tokens, keys, mids
)
# 9 to 20 digits, maybe spaced: phone numbers and PSIDs. Dates and small ids stay readable.
_PHONE = re.compile(r"(?<![\w.:-])\+?\d(?:[ -]?\d){8,19}(?![\w.:-])")
# PostgreSQL error details quote row values ("Failing row contains (...)", "Key (...)=(...)").
_DETAIL = re.compile(r"DETAIL:[^\n]*")
# Libraries whose INFO lines carry URLs with tokens or PSIDs, request paths with queries, or
# SQL statements (SQLAlchemy echoes SQL whenever its logger is enabled for INFO).
QUIET = ("httpx", "httpcore", "uvicorn.access", "sqlalchemy")


def redact(value: str) -> str:
    value = _DETAIL.sub(f"DETAIL: {REDACTED}", value)
    return _PHONE.sub(REDACTED, _SECRET.sub(REDACTED, value))


def scrub(_logger, _method: str, event: dict) -> dict:
    """The last processor before rendering: drop listed keys, redact token- and phone-like
    values (the message and any traceback included)."""
    return {
        key: redact(value) if isinstance(value, str) else value
        for key, value in event.items()
        if key.lower() not in DROP
    }


def configure(level: int = logging.INFO, stream: IO[str] | None = None) -> logging.Handler:
    """Route all logging to one JSON handler on stdout. Safe to call more than once."""
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=[
            structlog.stdlib.add_log_level,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.ExtraAdder(),
            structlog.processors.TimeStamper(fmt="iso", utc=True),
        ],
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.format_exc_info,
            scrub,
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
    )
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(formatter)
    handler.eta = True  # marks ours, so a second call replaces it
    root = logging.getLogger()
    root.handlers = [h for h in root.handlers if not getattr(h, "eta", False)] + [handler]
    root.setLevel(level)
    # Uvicorn's own loggers print plain text through their own handlers. Send them to ours.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    for name in QUIET:
        logging.getLogger(name).setLevel(logging.WARNING)
    return handler
