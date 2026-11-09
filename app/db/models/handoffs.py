"""Handoffs, Meta label state, and milestones (design §6.5)."""

from datetime import datetime

from sqlalchemy import ARRAY, CheckConstraint, ForeignKey, Index, Integer, Text, text, true
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IdPk, UpdatedAt


class Handoff(Base):
    __tablename__ = "handoffs"
    __table_args__ = (
        CheckConstraint("status IN ('open','resolved')", name="status"),
        CheckConstraint("resolution IN ('resolved_paused','returned_to_bot')", name="resolution"),
        # One open handoff per conversation (HND-01).
        Index(
            "one_open_handoff",
            "conversation_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )

    id: Mapped[IdPk]
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"))
    status: Mapped[str]
    primary_reason: Mapped[str]
    reasons: Mapped[list[str]] = mapped_column(ARRAY(Text))
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    opened_at: Mapped[CreatedAt]
    claimed_at: Mapped[datetime | None]
    resolved_at: Mapped[datetime | None]
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    resolution: Mapped[str | None]


class LabelDefinition(Base):
    __tablename__ = "label_definitions"

    key: Mapped[str] = mapped_column(primary_key=True)  # HUMAN_NEEDED, LINK_SENT, ...
    graph_label_id: Mapped[str | None]  # resolved once at setup
    page_label_name: Mapped[str]
    system_managed: Mapped[bool]
    enabled: Mapped[bool] = mapped_column(server_default=true())


class ContactLabel(Base):
    __tablename__ = "contact_labels"

    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), primary_key=True)
    label_key: Mapped[str] = mapped_column(ForeignKey("label_definitions.key"), primary_key=True)
    desired: Mapped[bool]
    desired_seq: Mapped[int]  # increments on every change
    observed: Mapped[bool | None]
    observed_seq: Mapped[int | None]
    sync_status: Mapped[str]  # pending, synced, failed_retrying, failed_permission
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    last_error: Mapped[str | None]
    updated_at: Mapped[UpdatedAt]


class Milestone(Base):
    __tablename__ = "milestones"

    # Counted once per contact.
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), primary_key=True)
    kind: Mapped[str] = mapped_column(primary_key=True)  # LINK_SENT, ..., CONVERTED
    evidence: Mapped[str]  # outbound id, staff reason, or event reference
    recorded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    recorded_at: Mapped[CreatedAt]
