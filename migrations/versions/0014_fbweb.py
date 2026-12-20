"""Messenger by browser, temporary until Meta verification (design §33, plan S30.3)

A browser Page is a Page with channel 'fbweb' (id 'fbweb:<Facebook Page id>'). Its mode (off,
test, live), test chat, bridge session, and delay ranges live on the Page. `fbweb_commands` is
the queue the bridge takes its work from: sends, the test reply, and the handoff marks.

Revision ID: 0014
Revises: 0013
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COMMAND_KINDS = "'send_text','send_file','send_test','mark_handoff','label_remove'"
COMMAND_STATUSES = "'waiting','running','done','failed','cancelled'"


def upgrade() -> None:
    op.drop_constraint("channel", "pages", type_="check")
    op.create_check_constraint("channel", "pages", "channel IN ('messenger','telegram','fbweb')")
    op.add_column("pages", sa.Column("fbweb_mode", sa.Text, nullable=False, server_default="off"))
    op.create_check_constraint("fbweb_mode", "pages", "fbweb_mode IN ('off','test','live')")
    op.add_column("pages", sa.Column("fbweb_test_psid", sa.Text))
    op.add_column("pages", sa.Column("fbweb_session", sa.Text))
    op.add_column("pages", sa.Column("fbweb_test_ok_at", sa.DateTime(timezone=True)))
    op.add_column("pages", sa.Column("fbweb_delays", JSONB))
    op.add_column("pages", sa.Column("fbweb_state", JSONB))  # the bridge's last report
    op.create_table(
        "fbweb_commands",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
        sa.Column("page_id", sa.Text, sa.ForeignKey("pages.id"), nullable=False),
        sa.Column("conversation_id", sa.BigInteger, sa.ForeignKey("conversations.id")),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("payload", JSONB, nullable=False),  # chat id, text or media id; no name
        sa.Column("status", sa.Text, nullable=False, server_default="waiting"),
        sa.Column("result", JSONB),  # outcome and a short reason, never screen text
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("claimed_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(f"kind IN ({COMMAND_KINDS})", name="kind"),
        sa.CheckConstraint(f"status IN ({COMMAND_STATUSES})", name="status"),
    )
    op.create_index(
        "fbweb_commands_waiting",
        "fbweb_commands",
        ["page_id", "id"],
        postgresql_where=sa.text("status = 'waiting'"),
    )
    op.create_index("fbweb_commands_conversation", "fbweb_commands", ["conversation_id"])


def downgrade() -> None:
    op.drop_table("fbweb_commands")
    for column in (
        "fbweb_state",
        "fbweb_delays",
        "fbweb_test_ok_at",
        "fbweb_session",
        "fbweb_test_psid",
    ):
        op.drop_column("pages", column)
    op.drop_constraint("fbweb_mode", "pages", type_="check")
    op.drop_column("pages", "fbweb_mode")
    op.execute("DELETE FROM pages WHERE channel = 'fbweb'")  # fails if anything still uses one
    op.drop_constraint("channel", "pages", type_="check")
    op.create_check_constraint("channel", "pages", "channel IN ('messenger','telegram')")
