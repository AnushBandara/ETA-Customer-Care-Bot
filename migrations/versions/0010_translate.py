"""Translate first (design §28, plan S26.2)

Pages get `translate_languages`; model attempts a `task` (select or translate); decisions
the English `translation` of the turn and its `translation_status`; evaluation runs whether
they `translate`.

Revision ID: 0010
Revises: 0009
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "pages",
        sa.Column("translate_languages", ARRAY(sa.Text), nullable=False, server_default="{}"),
    )
    op.add_column(
        "model_attempts", sa.Column("task", sa.Text, nullable=False, server_default="select")
    )
    op.create_check_constraint("task", "model_attempts", "task IN ('select','translate')")
    op.add_column("decisions", sa.Column("translation", sa.Text))
    op.add_column("decisions", sa.Column("translation_status", sa.Text))
    op.add_column(
        "runs",
        sa.Column("translate", sa.Boolean, nullable=False, server_default=sa.false()),
        schema="eval",
    )


def downgrade() -> None:
    op.drop_column("runs", "translate", schema="eval")
    op.drop_column("decisions", "translation_status")
    op.drop_column("decisions", "translation")
    op.drop_constraint("task", "model_attempts", type_="check")
    op.drop_column("model_attempts", "task")
    op.drop_column("pages", "translate_languages")
