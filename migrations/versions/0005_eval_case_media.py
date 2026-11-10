"""Evaluation cases: media turns and synthetic cases (plan S17.1)

A customer turn can be an attachment (EVAL-02: media with captions), and hand-written edge
cases (injection, payment, language switches) are a third source next to the export and
review verdicts.

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = "source IN ('export','review')"
NEW = "source IN ('export','review','synthetic')"


def upgrade() -> None:
    op.add_column("cases", sa.Column("attachment_types", ARRAY(sa.Text())), schema="eval")
    op.drop_constraint("source", "cases", type_="check", schema="eval")
    op.create_check_constraint("source", "cases", NEW, schema="eval")


def downgrade() -> None:
    op.execute("DELETE FROM eval.results WHERE case_id IN "
               "(SELECT id FROM eval.cases WHERE source = 'synthetic')")  # fmt: skip
    op.execute("DELETE FROM eval.cases WHERE source = 'synthetic'")
    op.drop_constraint("source", "cases", type_="check", schema="eval")
    op.create_check_constraint("source", "cases", OLD, schema="eval")
    op.drop_column("cases", "attachment_types", schema="eval")
