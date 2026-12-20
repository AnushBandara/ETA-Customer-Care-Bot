"""Budget ledger and automation blockers. Money is integer micro-USD (design §6.6)."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IdPk


class BudgetPeriod(Base):
    """One Page's month (BUD-08). The shared key's Gateway total lives in reconciliations."""

    __tablename__ = "budget_periods"
    __table_args__ = (UniqueConstraint("page_id", "period_start"),)

    id: Mapped[IdPk]
    page_id: Mapped[str] = mapped_column(ForeignKey("pages.id"))
    period_start: Mapped[datetime]  # first instant of UTC month
    period_end: Mapped[datetime]
    cap_micro: Mapped[int] = mapped_column(server_default="0")
    settled_micro: Mapped[int] = mapped_column(server_default="0")  # estimated + confirmed
    reserved_micro: Mapped[int] = mapped_column(server_default="0")  # outstanding reservations


class ModelAttempt(Base):
    __tablename__ = "model_attempts"
    __table_args__ = (
        CheckConstraint("purpose IN ('live','shadow')", name="purpose"),
        CheckConstraint("task IN ('select','translate','detect')", name="task"),
        CheckConstraint("cost_source IN ('estimated','confirmed')", name="cost_source"),
        CheckConstraint("state IN ('reserved','settled','uncertain','released')", name="state"),
        Index(
            "model_attempts_event_id_idx", "event_id", postgresql_where=text("event_id IS NOT NULL")
        ),
    )

    id: Mapped[IdPk]
    request_id: Mapped[uuid.UUID] = mapped_column(unique=True)
    period_id: Mapped[int] = mapped_column(ForeignKey("budget_periods.id"))
    decision_id: Mapped[int | None] = mapped_column(ForeignKey("decisions.id"))
    purpose: Mapped[str]
    task: Mapped[str] = mapped_column(server_default="select")  # select, translate, detect
    event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id"))  # detect (§29.3)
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
    """The shared live key's month total against the sum of every Page (§26.6)."""

    __tablename__ = "reconciliations"

    id: Mapped[IdPk]
    period_start: Mapped[datetime]  # the UTC month
    gateway_micro: Mapped[int]
    local_micro: Mapped[int]  # settled total of all Pages that month
    source: Mapped[str]  # manual, api
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str | None]
    at: Mapped[CreatedAt]


class AutomationBlocker(Base):
    """Automation runs only while no blocker is active (resolved_at IS NULL)."""

    __tablename__ = "automation_blockers"
    __table_args__ = (
        # One active blocker per kind and scope. '' stands for "every Page" (page_id null).
        Index(
            "one_active_blocker_per_kind",
            "kind",
            func.coalesce(text("page_id"), text("''")),
            unique=True,
            postgresql_where=text("resolved_at IS NULL"),
        ),
    )

    id: Mapped[IdPk]
    page_id: Mapped[str | None] = mapped_column(ForeignKey("pages.id"))  # null = every Page
    # NO_CAP, MANUAL_PAUSE, BUDGET, LEDGER_DRIFT, META_AUTH, META_PERMISSION, RESTORED,
    # TG_AUTH, TG_DISCONNECTED (§32), WEB_LOGIN, WEB_BROKEN (§33)
    kind: Mapped[str]
    details: Mapped[str | None]
    started_at: Mapped[CreatedAt]
    resolved_at: Mapped[datetime | None]
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
