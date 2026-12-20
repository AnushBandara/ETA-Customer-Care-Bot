"""Pages, languages, each Page's label IDs, Telegram connections, and browser commands
(design §26.1, §32.4, §33).

A Page's primary key is its Meta Page ID, the same text that conversations and events
already carry as `page_id`, so no lookup sits between a webhook entry and its Page.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import ARRAY, CheckConstraint, ForeignKey, Index, LargeBinary, Text, false, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IdPk, UpdatedAt

BUILTIN_LANGUAGES = ("si", "si-Latn", "en")
DEFAULT_HUMAN_LABEL = "Talk to a person"


class Language(Base):
    __tablename__ = "languages"

    code: Mapped[str] = mapped_column(primary_key=True)  # si, si-Latn, en, ta, ...
    name: Mapped[str]  # shown to staff
    menu_label: Mapped[str]  # persistent menu item
    script: Mapped[str | None]  # Unicode script for local detection, e.g. Taml (§26.5)
    builtin: Mapped[bool] = mapped_column(server_default=false())
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[CreatedAt]


class Page(Base):
    __tablename__ = "pages"
    # A paused Page is an active Page with a MANUAL_PAUSE blocker (§15.6); removed keeps history.
    __table_args__ = (
        CheckConstraint("status IN ('active','removed')", name="status"),
        CheckConstraint(
            "language_detector IN ('words','ai_unsure','ai_always')", name="language_detector"
        ),
        CheckConstraint("channel IN ('messenger','telegram','fbweb')", name="channel"),
        CheckConstraint("fbweb_mode IN ('off','test','live')", name="fbweb_mode"),
    )

    # The Meta Page ID, tg:<user id>, or fbweb:<Meta Page ID> for a browser Page (§33).
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    # messenger, telegram (a Telegram business account, §32), or fbweb (answered through the
    # Business Suite inbox in a browser, §33). Only messenger Pages have a token.
    channel: Mapped[str] = mapped_column(server_default="messenger")
    status: Mapped[str] = mapped_column(server_default="active")
    token_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)  # Fernet, §26.2
    token_checked_at: Mapped[datetime | None]
    languages: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{si,si-Latn,en}'")
    )
    # The languages where the model may choose a message (LANG-04). Empty: rules only.
    model_languages: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    # Translate first (§28): a subset of model_languages.
    translate_languages: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    # How a turn's language is found (§29): words, ai_unsure, or ai_always.
    language_detector: Mapped[str] = mapped_column(server_default="words")
    # Used when a customer's language is not known yet (§29.6). None: those turns go to staff.
    default_language: Mapped[str | None]
    menu_human_label: Mapped[str] = mapped_column(server_default=DEFAULT_HUMAN_LABEL)
    # [{"question": "...", "payload": "BTN:<id>" or "GET_STARTED"}]
    ice_breakers: Mapped[Any] = mapped_column(server_default=text("'[]'"))
    start_message_key: Mapped[str | None]  # Get Started reply; none hands off (§9.3)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[CreatedAt]
    # Browser Pages only (§33): off, test, or live; the chosen test chat; the bridge's login
    # session; when a test reply was last sent in that session; the delay ranges.
    fbweb_mode: Mapped[str] = mapped_column(server_default="off")
    fbweb_test_psid: Mapped[str | None]
    fbweb_session: Mapped[str | None]
    fbweb_test_ok_at: Mapped[datetime | None]
    fbweb_delays: Mapped[Any | None]
    # The bridge's last report: state, logged in, last inbox read, last error, recent chats.
    fbweb_state: Mapped[Any | None]


class PageLabel(Base):
    """A label's Graph ID on one Page. Labels belong to a Page, so each has its own (LBL-01)."""

    __tablename__ = "page_labels"

    page_id: Mapped[str] = mapped_column(ForeignKey("pages.id"), primary_key=True)
    label_key: Mapped[str] = mapped_column(ForeignKey("label_definitions.key"), primary_key=True)
    graph_label_id: Mapped[str]


class TelegramConnection(Base):
    """A Telegram business account that connected the customer bot (§32.4, TG-01).

    Every connection Telegram reports is kept. Nothing from it is saved until an admin approves
    it, which links it to a Page of channel telegram.
    """

    __tablename__ = "telegram_connections"
    __table_args__ = (
        CheckConstraint("status IN ('waiting','approved','ignored')", name="status"),
        Index("telegram_connections_page", "page_id"),
    )

    id: Mapped[str] = mapped_column(primary_key=True)  # Telegram's BusinessConnection.id
    user_id: Mapped[int]  # the business account, never a customer
    account_name: Mapped[str]  # shown to admins
    username: Mapped[str | None]
    rights: Mapped[Any] = mapped_column(server_default=text("'{}'"))  # BusinessBotRights
    is_enabled: Mapped[bool]
    status: Mapped[str] = mapped_column(server_default="waiting")
    page_id: Mapped[str | None] = mapped_column(ForeignKey("pages.id"))
    updated_at: Mapped[UpdatedAt]
    created_at: Mapped[CreatedAt]


class FbwebCommand(Base):
    """Work for the bridge of a browser Page (§33, plan §5.1): a send, the test reply, or a
    handoff mark. The bridge takes the oldest waiting one; a sender waits for its result."""

    __tablename__ = "fbweb_commands"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('send_text','send_file','send_test','mark_handoff','label_remove')",
            name="kind",
        ),
        CheckConstraint(
            "status IN ('waiting','running','done','failed','cancelled')", name="status"
        ),
        Index(
            "fbweb_commands_waiting", "page_id", "id", postgresql_where=text("status = 'waiting'")
        ),
        Index("fbweb_commands_conversation", "conversation_id"),
    )

    id: Mapped[IdPk]
    page_id: Mapped[str] = mapped_column(ForeignKey("pages.id"))
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversations.id"))
    kind: Mapped[str]
    payload: Mapped[Any]  # chat id, text or media id; never the customer's name
    status: Mapped[str] = mapped_column(server_default="waiting")
    result: Mapped[Any | None]  # outcome and a short reason, never screen text
    deadline: Mapped[datetime]
    attempts: Mapped[int] = mapped_column(server_default="0")
    claimed_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    created_at: Mapped[CreatedAt]
