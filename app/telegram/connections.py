"""Telegram business connections (design §32.8, TG-01, TG-07).

Every connection Telegram reports is saved, waiting for an admin. Only approved ones feed a
Page. The webhook keeps the approved list in memory, reloaded like the Page list (§26.3).
"""

import time
from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.db.models.pages import Page, TelegramConnection
from app.db.session import transaction
from app.pages import RELOAD_SECONDS, UNKNOWN_RELOAD_SECONDS
from app.telegram.parse import Approved, BusinessConnection

_approved: tuple[float, dict[str, Approved]] = (0.0, {})


def save_connection(connection: BusinessConnection) -> None:
    """Insert or update a connection from Telegram. Its status is the admin's: unchanged."""
    values = {
        "user_id": connection.user.id,
        "account_name": connection.account_name,
        "username": connection.user.username,
        "rights": connection.rights,
        "is_enabled": connection.is_enabled,
    }
    with transaction() as session:
        session.execute(
            insert(TelegramConnection)
            .values(id=connection.id, **values)
            .on_conflict_do_update(index_elements=["id"], set_={**values, "updated_at": func.now()})
        )


def approved_connections(wanted: Iterable[str] = ()) -> dict[str, Approved]:
    """Approved connections of active Pages, by connection id. Reloaded every RELOAD_SECONDS,
    and sooner (at most every UNKNOWN_RELOAD_SECONDS) when an update names one not listed."""
    global _approved
    loaded_at, approved = _approved
    age = time.monotonic() - loaded_at
    unknown = any(cid not in approved for cid in wanted)
    if loaded_at and age < RELOAD_SECONDS and not (unknown and age >= UNKNOWN_RELOAD_SECONDS):
        return approved
    with transaction() as session:
        rows = session.execute(
            select(TelegramConnection.id, TelegramConnection.page_id, TelegramConnection.user_id)
            .join(Page, Page.id == TelegramConnection.page_id)
            .where(TelegramConnection.status == "approved", Page.status == "active")
        ).all()
    approved = {cid: Approved(page_id, user_id) for cid, page_id, user_id in rows}
    _approved = (time.monotonic(), approved)
    return approved


def forget_approved() -> None:
    """Reload the approved list on the next update (after a change in this process)."""
    global _approved
    _approved = (0.0, {})
