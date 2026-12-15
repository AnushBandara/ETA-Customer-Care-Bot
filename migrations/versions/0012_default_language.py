"""Page default language (design §29.6, LANG-05)

A Page may name one of its languages as the default: a customer whose language is not
known yet (for example a first "hi") is answered in it instead of going to staff.

Revision ID: 0012
Revises: 0011
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("pages", sa.Column("default_language", sa.Text))


def downgrade() -> None:
    op.drop_column("pages", "default_language")
