"""Pages, languages, each Page's label IDs, and Telegram connections (design §26.1, §32.4).

A Page's primary key is its Meta Page ID, the same text that conversations and events
already carry as `page_id`, so no lookup sits between a webhook entry and its Page.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import ARRAY, CheckConstraint, ForeignKey, Index, LargeBinary, Text, false, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, UpdatedAt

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
        CheckConstraint("channel IN ('messenger','telegram')", name="channel"),
    )

    id: Mapped[str] = mapped_column(primary_key=True)  # the Meta Page ID, or tg:<user id>
    name: Mapped[str]
    # messenger, or telegram: a Telegram business account (§32). A Telegram Page has no token.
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
