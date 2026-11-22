"""Conversations and events (design §6.1)."""

from datetime import datetime
from typing import Any

from sqlalchemy import ARRAY, CheckConstraint, ForeignKey, Index, Text, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IdPk, UpdatedAt


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("page_id", "psid"),
        CheckConstraint("ownership IN ('bot','human')", name="ownership"),
    )

    id: Mapped[IdPk]
    page_id: Mapped[str] = mapped_column(ForeignKey("pages.id"))
    psid: Mapped[str]
    first_name: Mapped[str | None]  # local only, never sent to the model
    first_name_at: Mapped[datetime | None]
    language: Mapped[str | None] = mapped_column(ForeignKey("languages.code"))
    language_reason: Mapped[str | None]
    ownership: Mapped[str] = mapped_column(server_default="bot")
    bot_resume_after: Mapped[datetime | None]  # only turns after this can get replies
    revision: Mapped[int] = mapped_column(server_default="0")
    last_inbound_at: Mapped[datetime | None]  # Meta time of last eligible inbound
    last_bot_message_id: Mapped[int | None]  # predefined message last sent
    last_bot_sent_at: Mapped[datetime | None]
    pending_attachment: Mapped[bool] = mapped_column(server_default=false())
    first_referral: Mapped[Any | None]
    last_referral: Mapped[Any | None]
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        UniqueConstraint("page_id", "source_key"),
        CheckConstraint("direction IN ('in','out')", name="direction"),
        Index("events_conv_ts", "conversation_id", "meta_ts"),
    )

    id: Mapped[IdPk]
    page_id: Mapped[str]
    source_key: Mapped[str]  # mid, or sha256 fingerprint
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"))
    # text, attachment, quick_reply, postback, referral, echo_bot, echo_staff, echo_other
    kind: Mapped[str]
    direction: Mapped[str]
    meta_ts: Mapped[datetime]
    received_at: Mapped[CreatedAt]
    text: Mapped[str | None]  # purged by retention
    attachment_types: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    payload: Mapped[str | None]  # quick reply or postback payload
    app_id: Mapped[str | None]
    mid: Mapped[str | None]
    echo_metadata: Mapped[str | None]  # our outbound id, from Send API metadata
    actionable: Mapped[bool] = mapped_column(server_default=false())
    revision: Mapped[int | None]  # conversation revision this event created
    # The AI language detector's answer (§29.3), so a retried job never asks twice.
    ai_language: Mapped[str | None]
    ai_language_status: Mapped[str | None]  # ok unknown timeout rejected invalid no_budget
