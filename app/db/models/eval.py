"""Evaluation data in its own schema, `eval`. Live code never reads it (design §6.8, §20).

The design names the tables but not their columns. These are the minimum S12 (shadow) and
S17 (evaluation tooling) need; those stages add columns by migration if they need more.
Case text is anonymized before it gets here.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    ARRAY,
    CheckConstraint,
    Float,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IdPk

SCHEMA = "eval"


class EvalCase(Base):
    __tablename__ = "cases"
    __table_args__ = (
        UniqueConstraint("thread_id", "turn_index"),
        CheckConstraint("split IN ('tune','heldout')", name="split"),
        CheckConstraint("source IN ('export','review','synthetic')", name="source"),
        {"schema": SCHEMA},
    )

    id: Mapped[IdPk]
    thread_id: Mapped[str]  # random but stable id assigned by eval/prepare.py
    turn_index: Mapped[int] = mapped_column(Integer)
    split: Mapped[str]
    opener: Mapped[bool] = mapped_column(server_default=false())
    text: Mapped[str]  # anonymized customer turn; "" for an attachment without a caption
    attachment_types: Mapped[list[str] | None] = mapped_column(ARRAY(Text))  # a media turn
    context: Mapped[Any] = mapped_column(server_default=text("'[]'"))  # earlier turns
    expected_language: Mapped[str | None]
    reply_language: Mapped[str | None]  # of the staff reply, to score detectors (§29.5)
    acceptable_keys: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    handoff_required: Mapped[bool | None]  # null until labeled
    reason: Mapped[str | None]
    source: Mapped[str]
    created_at: Mapped[CreatedAt]


class EvalRun(Base):
    __tablename__ = "runs"
    __table_args__ = (
        CheckConstraint("route IN ('rules','rules+model','shadow','detect')", name="route"),
        {"schema": SCHEMA},
    )

    id: Mapped[IdPk]
    route: Mapped[str]
    page: Mapped[str | None]  # the Page whose messages the run used (§26)
    model: Mapped[str | None]
    price_version: Mapped[str | None]
    note: Mapped[str | None]
    translate: Mapped[bool] = mapped_column(server_default=false())  # §28.6
    started_at: Mapped[CreatedAt]
    finished_at: Mapped[datetime | None]


class EvalResult(Base):
    __tablename__ = "results"
    __table_args__ = (UniqueConstraint("run_id", "case_id"), {"schema": SCHEMA})

    id: Mapped[IdPk]
    run_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.runs.id"))
    case_id: Mapped[int | None] = mapped_column(ForeignKey(f"{SCHEMA}.cases.id"))  # null in shadow
    decision_id: Mapped[int | None]  # shadow only; no foreign key into live tables
    path: Mapped[str | None]  # payload, rule, model, handoff
    language: Mapped[str | None]
    choice: Mapped[str | None]  # message key or HANDOFF
    suitability: Mapped[str | None]
    # A decision model: the chosen option's probability, to tune the cut-off (S21).
    probability: Mapped[float | None] = mapped_column(Float)
    reason: Mapped[str | None]
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    cost_micro: Mapped[int | None]
    created_at: Mapped[CreatedAt]
