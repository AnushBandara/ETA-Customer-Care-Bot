"""Telegram business connections (design §32.8, TG-01, TG-07).

Every connection Telegram reports is saved, waiting for an admin. Only approved ones feed a
Page. The webhook keeps the approved list in memory, reloaded like the Page list (§26.3).
A connection that turns off or loses the right to reply pauses its Page (TG_DISCONNECTED);
an admin resolves that on Spend once the account is connected again.
"""

import time
from collections.abc import Iterable

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.budget.blockers import open_blocker
from app.budget.periods import current_period
from app.db.models.pages import Page, TelegramConnection
from app.db.session import transaction
from app.pages import (
    RELOAD_SECONDS,
    UNKNOWN_RELOAD_SECONDS,
    PageError,
    _audit,
    _name,
    forget_connected,
)
from app.telegram.parse import PAGE_PREFIX, Approved, BusinessConnection

DISCONNECTED = "The Telegram account turned the bot off or took away its right to reply."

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
        status, page_id = session.execute(
            insert(TelegramConnection)
            .values(id=connection.id, **values)
            .on_conflict_do_update(index_elements=["id"], set_={**values, "updated_at": func.now()})
            .returning(TelegramConnection.status, TelegramConnection.page_id)
        ).one()
        if status == "approved" and not can_reply(connection.is_enabled, connection.rights):
            open_blocker(session, "TG_DISCONNECTED", DISCONNECTED, page_id=page_id)


def can_reply(is_enabled: bool, rights: dict) -> bool:
    return bool(is_enabled and isinstance(rights, dict) and rights.get("can_reply"))


def approve(session: Session, connection_id: str, user_id: int) -> str:
    """Link a waiting or ignored connection to its account's Page, made or brought back here
    with a cap of 0 (NO_CAP) and the built-in languages. A connection the account made
    before is replaced. Returns the Page id. Raises PageError with a plain reason."""
    conn = session.get(TelegramConnection, connection_id, with_for_update=True)
    if conn is None or conn.status == "approved":
        raise PageError("This Telegram account is not waiting for approval.")
    if not can_reply(conn.is_enabled, conn.rights):
        raise PageError(
            "The account has not let the bot reply. In Telegram, turn the bot on for its chats "
            "with the right to reply, then approve."
        )
    page_id = f"{PAGE_PREFIX}{conn.user_id}"
    page = session.get(Page, page_id, with_for_update=True)
    if page is None or page.status == "removed":
        if page is None:
            page = Page(id=page_id, name="", channel="telegram", created_by=user_id)
            session.add(page)
        page.name = _name(conn.account_name[:100])
        page.status = "active"
        session.flush()
        period = current_period(session, page.id, lock=True)
        if period.cap_micro <= 0:
            open_blocker(
                session, "NO_CAP", "New Page. Set a monthly cap above 0.", user_id, page.id
            )
        _audit(session, user_id, "page_add", page.id, {"name": page.name, "channel": "telegram"})
    session.execute(  # an older connection of the same account stops feeding the Page
        update(TelegramConnection)
        .where(TelegramConnection.page_id == page_id, TelegramConnection.id != conn.id)
        .values(status="ignored", page_id=None, updated_at=func.now())
    )
    conn.status, conn.page_id = "approved", page_id
    _audit(session, user_id, "tg_approve", page_id, {"connection": conn.id})
    forget_approved()
    forget_connected()
    return page_id


def ignore(session: Session, connection_id: str, user_id: int) -> None:
    """Keep dropping a waiting connection's updates. An approved one is removed with its Page."""
    conn = session.get(TelegramConnection, connection_id, with_for_update=True)
    if conn is None or conn.status != "waiting":
        raise PageError("This Telegram account is not waiting for approval.")
    conn.status = "ignored"
    _audit(session, user_id, "tg_ignore", str(conn.user_id), {"connection": conn.id})


def connected(session: Session, page_id: str) -> bool:
    """The Page's approved connection is on and may reply."""
    row = session.execute(
        select(TelegramConnection.is_enabled, TelegramConnection.rights).where(
            TelegramConnection.page_id == page_id, TelegramConnection.status == "approved"
        )
    ).one_or_none()
    return row is not None and can_reply(row.is_enabled, row.rights)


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
