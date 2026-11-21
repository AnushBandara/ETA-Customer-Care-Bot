"""Files in messages (design §27, plan S25.2)

`media_files` holds each file once by checksum; `page_media` is Meta's saved copy per Page.
Versions get `files_first`; outbound replies get their bubbles (`parts`), how many went
(`parts_sent`), and Meta's id for each (`part_mids`).

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MAX_BYTES = 25 * 1024 * 1024  # Meta's limit for a saved attachment
KINDS = "'decide', 'send', 'label_sync', 'profile_fetch', 'blocker_handoff'"


def upgrade() -> None:
    op.create_table(
        "media_files",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
        sa.Column("sha256", sa.Text, nullable=False, unique=True),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("content_type", sa.Text, nullable=False),
        sa.Column("size_bytes", sa.Integer, nullable=False),
        sa.Column("original_name", sa.Text, nullable=False),
        sa.Column("content", sa.LargeBinary, nullable=False),
        sa.Column("uploaded_by", sa.BigInteger, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('image','video','audio')", name="kind"),
        sa.CheckConstraint(f"size_bytes BETWEEN 1 AND {MAX_BYTES}", name="size_bytes"),
    )  # fmt: skip
    op.create_table(
        "page_media",
        sa.Column("page_id", sa.Text, sa.ForeignKey("pages.id"), primary_key=True),
        sa.Column("media_id", sa.BigInteger, sa.ForeignKey("media_files.id"), primary_key=True),
        sa.Column("attachment_id", sa.Text, nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.add_column(
        "message_versions",
        sa.Column("files_first", sa.Boolean, nullable=False, server_default=sa.false()),
    )
    op.drop_constraint("kind", "jobs", type_="check")
    op.create_check_constraint("kind", "jobs", f"kind IN ({KINDS}, 'media_upload')")
    op.add_column("outbound_messages", sa.Column("parts", JSONB))
    op.add_column(
        "outbound_messages",
        sa.Column("parts_sent", sa.Integer, nullable=False, server_default="0"),
    )
    op.add_column(
        "outbound_messages",
        sa.Column("part_mids", ARRAY(sa.Text), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    for column in ("part_mids", "parts_sent", "parts"):
        op.drop_column("outbound_messages", column)
    op.drop_constraint("kind", "jobs", type_="check")
    op.create_check_constraint("kind", "jobs", f"kind IN ({KINDS})")
    op.drop_column("message_versions", "files_first")
    op.drop_table("page_media")
    op.drop_table("media_files")
