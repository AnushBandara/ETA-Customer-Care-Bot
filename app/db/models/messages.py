"""Predefined messages, versions, and the derived lookups (design §6.2)."""

from typing import Any

from sqlalchemy import (
    ARRAY,
    CheckConstraint,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IdPk


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("status IN ('enabled','disabled','archived')", name="status"),
        UniqueConstraint("page_id", "key"),
    )

    id: Mapped[IdPk]
    page_id: Mapped[str] = mapped_column(ForeignKey("pages.id"))  # set at creation (§26.1)
    key: Mapped[str]  # e.g. SEND_LINK, immutable, unique per Page
    name: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="disabled")
    model_available: Mapped[bool] = mapped_column(server_default=false())
    current_version_id: Mapped[int | None]
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[CreatedAt]


class MessageVersion(Base):
    __tablename__ = "message_versions"
    __table_args__ = (UniqueConstraint("message_id", "version"),)

    id: Mapped[IdPk]
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"))
    version: Mapped[int] = mapped_column(Integer)
    description: Mapped[str]  # model-facing and staff-facing
    variants: Mapped[Any]  # {"si": {"text": "...", "text_no_name": "..."}, ...}
    # [{"button_id", "labels": {lang: ...}, "target_key"}]
    buttons: Mapped[Any] = mapped_column(server_default=text("'[]'"))
    # [{"phrase", "language", "after_key", "window_min"}]
    triggers: Mapped[Any] = mapped_column(server_default=text("'[]'"))
    links: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    # Sending it sets the LINK_SENT label and milestone (plan S10.5).
    link_message: Mapped[bool] = mapped_column(server_default=false())
    # Files (§27): each variant may hold "files": [media_files.id, ...]; false = text first.
    files_first: Mapped[bool] = mapped_column(server_default=false())
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[CreatedAt]


class MessageTrigger(Base):
    """Derived lookup, rebuilt in the same transaction as a save or status change.

    Holds rows only for enabled messages.
    """

    __tablename__ = "message_triggers"
    # One message may use a phrase for several languages or contexts (design §24). The
    # unique index starts with the phrase, so it also serves the lookup.
    __table_args__ = (
        UniqueConstraint(
            "normalized_phrase",
            "message_id",
            "language",
            "after_message_id",
            name="message_triggers_phrase_key",
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: Mapped[IdPk]
    normalized_phrase: Mapped[str]
    language: Mapped[str | None]  # null = any
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"))
    after_message_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id"))
    window_min: Mapped[int | None] = mapped_column(Integer)


class ButtonPayload(Base):
    """Derived lookup for enabled messages: 'BTN:<button_id>' to message, per Page."""

    __tablename__ = "button_payloads"

    page_id: Mapped[str] = mapped_column(ForeignKey("pages.id"), primary_key=True)
    payload: Mapped[str] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"))


class AllowedLinkDomain(Base):
    __tablename__ = "allowed_link_domains"

    domain: Mapped[str] = mapped_column(primary_key=True)


class SensitiveTerm(Base):
    __tablename__ = "sensitive_terms"
    __table_args__ = (UniqueConstraint("normalized_term", "topic"),)

    id: Mapped[IdPk]
    normalized_term: Mapped[str]
    language: Mapped[str | None]
    topic: Mapped[str]
