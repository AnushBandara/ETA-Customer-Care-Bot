"""Language detector (design §29, plan S27.2)

Pages choose a `language_detector`; events keep the AI's `ai_language` and
`ai_language_status`, so a retried job never asks twice; model attempts gain the `detect`
task and the `event_id` they were for; evaluation cases the staff reply's language
(`reply_language`), and runs the `detect` route.

Revision ID: 0011
Revises: 0010
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "pages",
        sa.Column("language_detector", sa.Text, nullable=False, server_default="words"),
    )
    op.create_check_constraint(
        "language_detector", "pages", "language_detector IN ('words','ai_unsure','ai_always')"
    )
    op.add_column("events", sa.Column("ai_language", sa.Text))
    op.add_column("events", sa.Column("ai_language_status", sa.Text))
    op.drop_constraint("task", "model_attempts", type_="check")
    op.create_check_constraint("task", "model_attempts", "task IN ('select','translate','detect')")
    op.add_column(
        "model_attempts", sa.Column("event_id", sa.BigInteger, sa.ForeignKey("events.id"))
    )
    op.create_index(
        "model_attempts_event_id_idx", "model_attempts", ["event_id"],
        postgresql_where=sa.text("event_id IS NOT NULL"),
    )  # fmt: skip
    op.add_column("cases", sa.Column("reply_language", sa.Text), schema="eval")
    op.drop_constraint("route", "runs", type_="check", schema="eval")
    op.create_check_constraint(
        "route", "runs", "route IN ('rules','rules+model','shadow','detect')", schema="eval"
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM eval.results WHERE run_id IN (SELECT id FROM eval.runs WHERE route = 'detect')"
    )
    op.execute("DELETE FROM eval.runs WHERE route = 'detect'")
    op.drop_constraint("route", "runs", type_="check", schema="eval")
    op.create_check_constraint(
        "route", "runs", "route IN ('rules','rules+model','shadow')", schema="eval"
    )
    op.drop_column("cases", "reply_language", schema="eval")
    op.drop_index("model_attempts_event_id_idx", "model_attempts")
    op.drop_column("model_attempts", "event_id")
    op.execute("DELETE FROM model_attempts WHERE task = 'detect'")
    op.drop_constraint("task", "model_attempts", type_="check")
    op.create_check_constraint("task", "model_attempts", "task IN ('select','translate')")
    op.drop_column("events", "ai_language_status")
    op.drop_column("events", "ai_language")
    op.drop_constraint("language_detector", "pages", type_="check")
    op.drop_column("pages", "language_detector")
