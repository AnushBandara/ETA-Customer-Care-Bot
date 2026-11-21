"""Evaluation results keep the decision model's probability (plan S21)

The chosen option's probability, so the suitability cut-off can be tuned from one run
instead of one run per cut-off. Null for rules and chat models.

Revision ID: 0008
Revises: 0007
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("results", sa.Column("probability", sa.Float()), schema="eval")


def downgrade() -> None:
    op.drop_column("results", "probability", schema="eval")
