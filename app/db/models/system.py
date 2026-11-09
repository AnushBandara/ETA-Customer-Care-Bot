"""Audit log, runtime settings, heartbeats, and alerts (design §6.7)."""

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IdPk, UpdatedAt


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[IdPk]
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str]
    target_type: Mapped[str | None]
    target_id: Mapped[str | None]
    details: Mapped[Any | None]
    at: Mapped[CreatedAt]


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[Any]  # JSON; a JSON null is a value, not a missing row
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[UpdatedAt]


class Heartbeat(Base):
    __tablename__ = "heartbeats"

    component: Mapped[str] = mapped_column(primary_key=True)
    instance: Mapped[str] = mapped_column(primary_key=True)
    at: Mapped[datetime]


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (CheckConstraint("status IN ('firing','resolved')", name="status"),)

    key: Mapped[str] = mapped_column(primary_key=True)
    status: Mapped[str]
    summary: Mapped[str]
    first_at: Mapped[datetime]
    last_notified_at: Mapped[datetime | None]
