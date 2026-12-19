"""Telegram Business (design §32.4, plan S28.2)

A connected Telegram business account is a Page with channel 'telegram' (id 'tg:<user id>'),
so everything keyed by a Page works unchanged. `telegram_connections` keeps every connection
Telegram tells the bot about; an admin approves one before anything from it is saved. Jobs
gain `tg_read` (mark a customer's messages read after a bot reply, §32.7).

Revision ID: 0013
Revises: 0012
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = "'decide', 'send', 'label_sync', 'profile_fetch', 'blocker_handoff', 'media_upload'"


def _now(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    op.add_column(
        "pages", sa.Column("channel", sa.Text, nullable=False, server_default="messenger")
    )
    op.create_check_constraint("channel", "pages", "channel IN ('messenger','telegram')")
    op.create_table(
        "telegram_connections",
        sa.Column("id", sa.Text, primary_key=True),  # Telegram's BusinessConnection.id
        sa.Column("user_id", sa.BigInteger, nullable=False),  # the business account
        sa.Column("account_name", sa.Text, nullable=False),
        sa.Column("username", sa.Text),
        sa.Column("rights", JSONB, nullable=False, server_default=sa.text("'{}'")),
        sa.Column("is_enabled", sa.Boolean, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="waiting"),
        sa.Column("page_id", sa.Text, sa.ForeignKey("pages.id")),
        _now("updated_at"),
        _now("created_at"),
        sa.CheckConstraint("status IN ('waiting','approved','ignored')", name="status"),
    )
    op.create_index("telegram_connections_page", "telegram_connections", ["page_id"])
    op.drop_constraint("kind", "jobs", type_="check")
    op.create_check_constraint("kind", "jobs", f"kind IN ({KINDS}, 'tg_read')")


def downgrade() -> None:
    op.execute("DELETE FROM jobs WHERE kind = 'tg_read'")
    op.drop_constraint("kind", "jobs", type_="check")
    op.create_check_constraint("kind", "jobs", f"kind IN ({KINDS})")
    op.drop_index("telegram_connections_page", table_name="telegram_connections")
    op.drop_table("telegram_connections")
    op.drop_constraint("channel", "pages", type_="check")
    op.drop_column("pages", "channel")
