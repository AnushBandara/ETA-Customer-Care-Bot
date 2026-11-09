"""Predefined messages, versions, and the derived lookups (design §6.2)."""

from typing import Any

from sqlalchemy import (
    ARRAY,
    CheckConstraint,
    ForeignKey,
    Index,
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
    )

    id: Mapped[IdPk]
    key: Mapped[str] = mapped_column(unique=True)  # e.g. SEND_LINK, immutable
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
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[CreatedAt]


class MessageTrigger(Base):
    """Derived lookup, rebuilt in the same transaction as a save or status change.

    Holds rows only for enabled messages.
    """

    __tablename__ = "message_triggers"
    __table_args__ = (Index("message_triggers_phrase", "normalized_phrase"),)

    normalized_phrase: Mapped[str] = mapped_column(primary_key=True)
    language: Mapped[str | None]  # null = any
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), primary_key=True)
    after_message_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id"))
    window_min: Mapped[int | None] = mapped_column(Integer)


class ButtonPayload(Base):
    """Derived lookup for enabled messages: 'BTN:<button_id>' to message."""

    __tablename__ = "button_payloads"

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
