"""Decisions, outbound sends, and review items (design §6.3)."""

from datetime import datetime
from typing import Any

from sqlalchemy import ARRAY, CheckConstraint, ForeignKey, Index, Integer, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IdPk


class Decision(Base):
    __tablename__ = "decisions"
    __table_args__ = (CheckConstraint("path IN ('payload','rule','model','handoff')", name="path"),)

    id: Mapped[IdPk]
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"))
    # One decision per actionable turn.
    trigger_event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), unique=True)
    revision: Mapped[int]
    path: Mapped[str]
    language: Mapped[str | None]
    language_reason: Mapped[str | None]
    message_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id"))
    handoff_reason: Mapped[str | None]
    model_attempt_id: Mapped[int | None]
    suitability: Mapped[str | None]
    # Translate first (§28): the latest turn in English, for staff (customer content), and
    # ok or why the original text was used (timeout, rejected, invalid, no_budget).
    translation: Mapped[str | None]
    translation_status: Mapped[str | None]
    # awaiting_model, selected, superseded, handed_off, sent, cancelled
    status: Mapped[str]
    created_at: Mapped[CreatedAt]


class OutboundMessage(Base):
    __tablename__ = "outbound_messages"
    __table_args__ = (
        Index(
            "outbound_status",
            "status",
            postgresql_where=text("status IN ('dispatching','uncertain')"),
        ),
    )

    id: Mapped[IdPk]
    # One send per turn.
    decision_id: Mapped[int] = mapped_column(ForeignKey("decisions.id"), unique=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"))
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"))
    message_version_id: Mapped[int | None] = mapped_column(ForeignKey("message_versions.id"))
    language: Mapped[str | None]
    used_name: Mapped[bool | None]
    rendered_text: Mapped[str | None]
    quick_replies: Mapped[Any | None]
    # queued, authorized, dispatching, sent, failed, uncertain, cancelled
    status: Mapped[str]
    meta_mid: Mapped[str | None]
    authorized_at: Mapped[datetime | None]
    dispatched_at: Mapped[datetime | None]
    accepted_at: Mapped[datetime | None]
    error_code: Mapped[str | None]
    error_detail: Mapped[str | None]
    # The bubbles fixed at authorization (§27.4): [{"type": "text", "text": ...},
    # {"type": "file", "media_id": 12, "kind": "image"}]; null for a text-only reply.
    parts: Mapped[Any | None]
    parts_sent: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    part_mids: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))


class ReviewItem(Base):
    __tablename__ = "review_items"
    __table_args__ = (
        CheckConstraint("status IN ('open','done')", name="status"),
        CheckConstraint(
            "verdict IN ('correct','wrong_message','wrong_language',"
            "'should_handoff','name_problem')",
            name="verdict",
        ),
        Index("review_open", "created_at", postgresql_where=text("status = 'open'")),
    )

    id: Mapped[IdPk]
    outbound_id: Mapped[int] = mapped_column(ForeignKey("outbound_messages.id"), unique=True)
    status: Mapped[str] = mapped_column(server_default="open")
    verdict: Mapped[str | None]
    note: Mapped[str | None]
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None]
    created_at: Mapped[CreatedAt]
