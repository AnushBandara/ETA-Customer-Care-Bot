"""Runtime settings stored in the `settings` table (design §6.7). Admins change them in S14."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.system import Setting


def get_setting(session: Session, key: str, default: Any = None) -> Any:
    """The stored JSON value, or `default` when the row is missing or holds JSON null."""
    value = session.scalar(select(Setting.value).where(Setting.key == key))
    return default if value is None else value
