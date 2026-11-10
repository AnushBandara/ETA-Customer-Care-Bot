"""blocker_handoff job kind (plan S11.1)

When a blocker opens, a durable job hands off queued replies (design §15.6).

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = "kind IN ('decide','send','label_sync','profile_fetch')"
NEW = "kind IN ('decide','send','label_sync','profile_fetch','blocker_handoff')"


def upgrade() -> None:
    op.drop_constraint("kind", "jobs", type_="check")
    op.create_check_constraint("kind", "jobs", NEW)


def downgrade() -> None:
    op.execute("DELETE FROM jobs WHERE kind = 'blocker_handoff'")
    op.drop_constraint("kind", "jobs", type_="check")
    op.create_check_constraint("kind", "jobs", OLD)
