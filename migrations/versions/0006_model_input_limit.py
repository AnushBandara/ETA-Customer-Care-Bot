"""Model input limit 1500 → 3000 tokens (plan S21)

With the client's 16 messages, the candidate descriptions alone came to the old limit, so
the model got no earlier turns, or no call at all. Only a value still at the old default
changes; an admin's own value stays.

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _move(old: int, new: int) -> None:
    op.get_bind().execute(
        sa.text(
            "UPDATE settings SET value = to_jsonb(CAST(:new AS integer)) "
            "WHERE key = 'model_max_input_tokens' AND value = to_jsonb(CAST(:old AS integer))"
        ),
        {"old": old, "new": new},
    )


def upgrade() -> None:
    _move(1500, 3000)


def downgrade() -> None:
    _move(3000, 1500)
