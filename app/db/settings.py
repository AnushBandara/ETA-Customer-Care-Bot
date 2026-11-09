"""Runtime settings stored in the `settings` table (design §6.7). Admins change them in S14."""

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.system import Setting


def get_setting(session: Session, key: str, default: Any = None) -> Any:
    """The stored JSON value, or `default` when the row is missing or holds JSON null."""
    value = session.scalar(select(Setting.value).where(Setting.key == key))
    return default if value is None else value


DEFAULT_REPLY_DEADLINE = 300  # seconds (MSG-05)


def reply_deadline(session: Session) -> timedelta:
    """The maximum age of a customer turn that may still get an automated reply."""
    return timedelta(
        seconds=get_int_setting(session, "reply_deadline_seconds", DEFAULT_REPLY_DEADLINE)
    )


def get_int_setting(session: Session, key: str, default: int) -> int:
    """A whole number of at least 0. A missing or unusable value gives `default`, so a bad
    admin entry can never stop the handlers."""
    try:
        return max(0, int(get_setting(session, key, default)))
    except (TypeError, ValueError):
        return default
