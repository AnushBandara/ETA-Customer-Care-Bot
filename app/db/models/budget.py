"""Budget ledger and automation blockers. Money is integer micro-USD (design §6.6)."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IdPk


class BudgetPeriod(Base):
    __tablename__ = "budget_periods"

    id: Mapped[IdPk]
    period_start: Mapped[datetime] = mapped_column(unique=True)  # first instant of UTC month
    period_end: Mapped[datetime]
    cap_micro: Mapped[int] = mapped_column(server_default="0")
    settled_micro: Mapped[int] = mapped_column(server_default="0")  # estimated + confirmed
    reserved_micro: Mapped[int] = mapped_column(server_default="0")  # outstanding reservations
    gateway_micro: Mapped[int | None]  # latest reconciled key total
    gateway_checked_at: Mapped[datetime | None]


class ModelAttempt(Base):
    __tablename__ = "model_attempts"
    __table_args__ = (
        CheckConstraint("purpose IN ('live','shadow')", name="purpose"),
        CheckConstraint("cost_source IN ('estimated','confirmed')", name="cost_source"),
        CheckConstraint("state IN ('reserved','settled','uncertain','released')", name="state"),
    )

    id: Mapped[IdPk]
    request_id: Mapped[uuid.UUID] = mapped_column(unique=True)
    period_id: Mapped[int] = mapped_column(ForeignKey("budget_periods.id"))
    decision_id: Mapped[int | None] = mapped_column(ForeignKey("decisions.id"))
    purpose: Mapped[str]
    model: Mapped[str]
    price_version: Mapped[str]
    reserved_micro: Mapped[int]
    cost_micro: Mapped[int | None]
    cost_source: Mapped[str | None]
    tokens_in: Mapped[int | None] = mapped_column(Integer)
    tokens_out: Mapped[int | None] = mapped_column(Integer)
    state: Mapped[str]
    # selected, handoff, invalid, timeout, rejected, budget_rejected
    outcome: Mapped[str | None]
    dispatched_at: Mapped[datetime | None]
    settled_at: Mapped[datetime | None]


class ModelPrice(Base):
    __tablename__ = "model_prices"

    price_version: Mapped[str] = mapped_column(primary_key=True)
    model: Mapped[str]
    input_per_mtok: Mapped[int]  # micro-USD per million tokens
    output_per_mtok: Mapped[int]
    effective_from: Mapped[datetime]


class CapChange(Base):
    __tablename__ = "cap_changes"

    id: Mapped[IdPk]
    period_id: Mapped[int] = mapped_column(ForeignKey("budget_periods.id"))
    old_micro: Mapped[int]
    new_micro: Mapped[int]
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    at: Mapped[CreatedAt]


class Reconciliation(Base):
    __tablename__ = "reconciliations"

    id: Mapped[IdPk]
    period_id: Mapped[int] = mapped_column(ForeignKey("budget_periods.id"))
    gateway_micro: Mapped[int]
    local_micro: Mapped[int]
    source: Mapped[str]  # manual, api
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str | None]
    at: Mapped[CreatedAt]


class AutomationBlocker(Base):
    """Automation runs only while no blocker is active (resolved_at IS NULL)."""

    __tablename__ = "automation_blockers"
    __table_args__ = (
        Index(
            "one_active_blocker_per_kind",
            "kind",
            unique=True,
            postgresql_where=text("resolved_at IS NULL"),
        ),
    )

    id: Mapped[IdPk]
    # NO_CAP, MANUAL_PAUSE, BUDGET, LEDGER_DRIFT, META_AUTH, META_PERMISSION, RESTORED
    kind: Mapped[str]
    details: Mapped[str | None]
    started_at: Mapped[CreatedAt]
    resolved_at: Mapped[datetime | None]
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
