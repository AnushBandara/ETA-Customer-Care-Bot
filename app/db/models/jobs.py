"""Durable job state; Redis is only the broker (design §6.4)."""

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IdPk, UpdatedAt


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('decide','send','label_sync','profile_fetch','blocker_handoff',"
            "'media_upload','tg_read')",
            name="kind",
        ),
        CheckConstraint(
            "status IN ('pending','claimed','done','cancelled','failed')", name="status"
        ),
        Index("jobs_due", "due_at", postgresql_where=text("status = 'pending'")),
        Index("jobs_claim", "claimed_until", postgresql_where=text("status = 'claimed'")),
    )

    id: Mapped[IdPk]
    kind: Mapped[str]
    queue: Mapped[str]
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversations.id"))
    ref_id: Mapped[int | None]  # event id, outbound id, or label row id
    # e.g. 'decide:<event_id>', 'send:<outbound_id>'
    idempotency_key: Mapped[str] = mapped_column(unique=True)
    status: Mapped[str] = mapped_column(server_default="pending")
    due_at: Mapped[datetime] = mapped_column(server_default=func.now())
    claimed_until: Mapped[datetime | None]
    enqueued_at: Mapped[datetime | None]
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    last_error: Mapped[str | None]
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]
