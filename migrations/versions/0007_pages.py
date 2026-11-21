"""Multiple Pages and added languages (design §26, plan S24.1)

New tables `languages`, `pages`, and `page_labels`. Messages, button payloads, budget
periods, and blockers get a Page. The first Page comes from META_PAGE_ID and
META_PAGE_ACCESS_TOKEN (§26.8); every existing row moves to it, with the model switched on
for its languages so the running bot behaves as before. Without META_PAGE_ID there is no
first Page: existing messages then stop the upgrade, and the seeded budget row and NO_CAP
blocker go, because each Page gets its own when it is added.

Revision ID: 0007
Revises: 0006
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from app.config import get_settings

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LANGUAGES = [  # code, name, menu label, script
    ("si", "Sinhala", "සිංහල", "Sinh"),
    ("si-Latn", "Singlish", "Singlish", None),
    ("en", "English", "English", None),
]
PAGE_BLOCKERS = ("NO_CAP", "BUDGET", "META_AUTH", "META_PERMISSION")
MOVED_SETTINGS = ("menu_labels", "ice_breakers", "start_message_key")


def _x(sql: str, **params):
    return op.get_bind().execute(sa.text(sql), params)


def upgrade() -> None:
    op.create_table(
        "languages",
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("menu_label", sa.Text(), nullable=False),
        sa.Column("script", sa.Text(), nullable=True),
        sa.Column("builtin", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"],
                                name=op.f("languages_created_by_fkey")),
        sa.PrimaryKeyConstraint("code", name=op.f("languages_pkey")),
    )  # fmt: skip
    op.create_table(
        "pages",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="active", nullable=False),
        sa.Column("token_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("token_checked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("languages", ARRAY(sa.Text()), server_default=sa.text("'{si,si-Latn,en}'"),
                  nullable=False),
        sa.Column("model_languages", ARRAY(sa.Text()), server_default=sa.text("'{}'"),
                  nullable=False),
        sa.Column("menu_human_label", sa.Text(), server_default="Talk to a person",
                  nullable=False),
        sa.Column("ice_breakers", JSONB(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("start_message_key", sa.Text(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.CheckConstraint("status IN ('active','removed')", name=op.f("pages_status_check")),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("pages_created_by_fkey")),
        sa.PrimaryKeyConstraint("id", name=op.f("pages_pkey")),
    )  # fmt: skip
    op.create_table(
        "page_labels",
        sa.Column("page_id", sa.Text(), nullable=False),
        sa.Column("label_key", sa.Text(), nullable=False),
        sa.Column("graph_label_id", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["label_key"], ["label_definitions.key"],
                                name=op.f("page_labels_label_key_fkey")),
        sa.ForeignKeyConstraint(["page_id"], ["pages.id"], name=op.f("page_labels_page_id_fkey")),
        sa.PrimaryKeyConstraint("page_id", "label_key", name=op.f("page_labels_pkey")),
    )  # fmt: skip

    labels = _x("SELECT value FROM settings WHERE key = 'menu_labels'").scalar() or {}
    for code, name, menu, script in LANGUAGES:
        label = labels.get(code) if isinstance(labels.get(code), str) else menu
        _x(
            "INSERT INTO languages (code, name, menu_label, script, builtin) "
            "VALUES (:code, :name, :menu, :script, true)",
            code=code, name=name, menu=label, script=script,
        )  # fmt: skip

    first = _first_page(labels)
    # Conversations of any other Page (old test or demo data) keep a removed Page row.
    _x(
        "INSERT INTO pages (id, name, status) SELECT DISTINCT page_id, 'Page ' || page_id, "
        "'removed' FROM conversations WHERE page_id NOT IN (SELECT id FROM pages)"
    )
    _x(f"DELETE FROM settings WHERE key IN {MOVED_SETTINGS}")  # noqa: S608  constants

    # Messages and button payloads.
    op.add_column("messages", sa.Column("page_id", sa.Text(), nullable=True))
    if first is None and _x("SELECT count(*) FROM messages").scalar():
        raise RuntimeError("Messages exist: set META_PAGE_ID so they get a Page (design §26.8)")
    _x("UPDATE messages SET page_id = :p", p=first)
    op.alter_column("messages", "page_id", nullable=False)
    op.create_foreign_key(op.f("messages_page_id_fkey"), "messages", "pages", ["page_id"], ["id"])
    op.drop_constraint(op.f("messages_key_key"), "messages", type_="unique")
    op.create_unique_constraint(op.f("messages_page_id_key_key"), "messages", ["page_id", "key"])

    op.add_column("button_payloads", sa.Column("page_id", sa.Text(), nullable=True))
    _x("UPDATE button_payloads b SET page_id = m.page_id FROM messages m WHERE m.id = b.message_id")
    op.alter_column("button_payloads", "page_id", nullable=False)
    op.drop_constraint(op.f("button_payloads_pkey"), "button_payloads", type_="primary")
    op.create_primary_key(op.f("button_payloads_pkey"), "button_payloads", ["page_id", "payload"])
    op.create_foreign_key(
        op.f("button_payloads_page_id_fkey"), "button_payloads", "pages", ["page_id"], ["id"]
    )

    # Label IDs move to the first Page.
    if first is not None:
        _x(
            "INSERT INTO page_labels (page_id, label_key, graph_label_id) SELECT :p, key, "
            "graph_label_id FROM label_definitions WHERE graph_label_id IS NOT NULL",
            p=first,
        )
    op.drop_column("label_definitions", "graph_label_id")

    # Budget: reconciliations keep the month, then each period gets a Page.
    op.add_column(
        "reconciliations", sa.Column("period_start", sa.TIMESTAMP(timezone=True), nullable=True)
    )
    _x(
        "UPDATE reconciliations r SET period_start = b.period_start FROM budget_periods b "
        "WHERE b.id = r.period_id"
    )
    op.alter_column("reconciliations", "period_start", nullable=False)
    op.drop_constraint(
        op.f("reconciliations_period_id_fkey"), "reconciliations", type_="foreignkey"
    )
    op.drop_column("reconciliations", "period_id")

    op.add_column("budget_periods", sa.Column("page_id", sa.Text(), nullable=True))
    if first is None:
        if _x("SELECT count(*) FROM model_attempts").scalar():
            raise RuntimeError("Model attempts exist: set META_PAGE_ID (design §26.8)")
        _x("DELETE FROM cap_changes")
        _x("DELETE FROM budget_periods")
    _x("UPDATE budget_periods SET page_id = :p", p=first)
    op.alter_column("budget_periods", "page_id", nullable=False)
    op.create_foreign_key(
        op.f("budget_periods_page_id_fkey"), "budget_periods", "pages", ["page_id"], ["id"]
    )
    op.drop_constraint(op.f("budget_periods_period_start_key"), "budget_periods", type_="unique")
    op.create_unique_constraint(
        op.f("budget_periods_page_id_period_start_key"), "budget_periods",
        ["page_id", "period_start"],
    )  # fmt: skip
    op.drop_column("budget_periods", "gateway_micro")
    op.drop_column("budget_periods", "gateway_checked_at")

    # Blockers: money and token blockers belong to a Page; the rest stay for every Page.
    op.add_column("automation_blockers", sa.Column("page_id", sa.Text(), nullable=True))
    op.create_foreign_key(
        op.f("automation_blockers_page_id_fkey"), "automation_blockers", "pages",
        ["page_id"], ["id"],
    )  # fmt: skip
    if first is None:
        _x(f"DELETE FROM automation_blockers WHERE kind IN {PAGE_BLOCKERS}")  # noqa: S608
    else:
        sql = f"UPDATE automation_blockers SET page_id = :p WHERE kind IN {PAGE_BLOCKERS}"  # noqa: S608
        _x(sql, p=first)
    op.drop_index("one_active_blocker_per_kind", table_name="automation_blockers")
    op.create_index(
        "one_active_blocker_per_kind", "automation_blockers",
        ["kind", sa.text("coalesce(page_id, '')")], unique=True,
        postgresql_where=sa.text("resolved_at IS NULL"),
    )  # fmt: skip

    # Conversations point at their Page and a known language.
    op.drop_constraint(op.f("conversations_language_check"), "conversations", type_="check")
    op.create_foreign_key(
        op.f("conversations_page_id_fkey"), "conversations", "pages", ["page_id"], ["id"]
    )
    op.create_foreign_key(
        op.f("conversations_language_fkey"), "conversations", "languages", ["language"], ["code"]
    )
    op.add_column("runs", sa.Column("page", sa.Text(), nullable=True), schema="eval")


def _first_page(labels: dict) -> str | None:
    """Create the first Page from the environment (§26.8). Returns its ID, or None."""
    settings = get_settings()
    if not settings.meta_page_id:
        return None
    token = settings.meta_page_access_token
    blob = None
    if token is not None and token.get_secret_value():
        from app.meta.tokens import encrypt  # fails clearly without PAGE_TOKEN_KEY

        blob = encrypt(token.get_secret_value())

    def setting(key: str):
        return _x("SELECT value FROM settings WHERE key = :k", k=key).scalar()

    human = labels.get("human") if isinstance(labels.get("human"), str) else "Talk to a person"
    _x(
        "INSERT INTO pages (id, name, status, token_encrypted, model_languages, "
        "menu_human_label, ice_breakers, start_message_key) VALUES (:id, :name, 'active', "
        ":blob, '{si,si-Latn,en}', :human, CAST(:breakers AS jsonb), :start)",
        id=settings.meta_page_id, name=f"Page {settings.meta_page_id}", blob=blob, human=human,
        breakers=json.dumps(setting("ice_breakers") or []), start=setting("start_message_key"),
    )  # fmt: skip
    return settings.meta_page_id


def downgrade() -> None:
    """Back to one Page. The oldest Page is kept. Other Pages' rows are merged into it or
    renamed, so the old unique rules hold; this loses which Page they came from."""
    keep = _x("SELECT id FROM pages ORDER BY created_at, id LIMIT 1").scalar()
    op.drop_column("runs", "page", schema="eval")

    op.drop_constraint(op.f("conversations_language_fkey"), "conversations", type_="foreignkey")
    op.drop_constraint(op.f("conversations_page_id_fkey"), "conversations", type_="foreignkey")
    _x("UPDATE conversations SET language = NULL WHERE language NOT IN ('si','si-Latn','en')")
    op.create_check_constraint(
        op.f("conversations_language_check"), "conversations", "language IN ('si','si-Latn','en')"
    )

    if keep is not None:
        page = _x(
            "SELECT menu_human_label, ice_breakers, start_message_key FROM pages WHERE id = :p",
            p=keep,
        ).one()
        labels = {"human": page.menu_human_label} | dict(
            _x("SELECT code, menu_label FROM languages WHERE builtin").all()
        )
        for key, value in (("menu_labels", labels), ("ice_breakers", page.ice_breakers),
                           ("start_message_key", page.start_message_key)):  # fmt: skip
            _x(
                "INSERT INTO settings (key, value) VALUES (:k, CAST(:v AS jsonb)) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                k=key, v=json.dumps(value),
            )  # fmt: skip

    # Blockers: one active per kind again; later duplicates are resolved.
    op.drop_index("one_active_blocker_per_kind", table_name="automation_blockers")
    _x(
        "UPDATE automation_blockers b SET resolved_at = now() WHERE resolved_at IS NULL AND "
        "EXISTS (SELECT 1 FROM automation_blockers o WHERE o.kind = b.kind AND "
        "o.resolved_at IS NULL AND o.id < b.id)"
    )
    op.drop_constraint(
        op.f("automation_blockers_page_id_fkey"), "automation_blockers", type_="foreignkey"
    )
    op.drop_column("automation_blockers", "page_id")
    op.create_index(
        "one_active_blocker_per_kind", "automation_blockers", ["kind"], unique=True,
        postgresql_where=sa.text("resolved_at IS NULL"),
    )  # fmt: skip

    # Budget: one period per month again; the kept row takes the others' amounts and rows.
    op.add_column("budget_periods", sa.Column("gateway_micro", sa.BigInteger(), nullable=True))
    op.add_column(
        "budget_periods",
        sa.Column("gateway_checked_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.drop_constraint(
        op.f("budget_periods_page_id_period_start_key"), "budget_periods", type_="unique"
    )
    _x(
        """
        CREATE TEMP TABLE period_map ON COMMIT DROP AS
        SELECT b.id AS old_id, first_value(b.id) OVER (
            PARTITION BY b.period_start
            ORDER BY (b.page_id IS NOT DISTINCT FROM CAST(:keep AS text)) DESC, b.id
        ) AS new_id FROM budget_periods b
        """,
        keep=keep,
    )
    _x(
        "UPDATE budget_periods k SET settled_micro = s.settled, reserved_micro = s.reserved "
        "FROM (SELECT m.new_id, sum(b.settled_micro) AS settled, sum(b.reserved_micro) "
        "AS reserved FROM budget_periods b JOIN period_map m ON m.old_id = b.id "
        "GROUP BY m.new_id) s WHERE k.id = s.new_id"
    )
    for table in ("model_attempts", "cap_changes"):
        _x(
            f"UPDATE {table} t SET period_id = m.new_id FROM period_map m "  # noqa: S608
            "WHERE m.old_id = t.period_id AND m.old_id <> m.new_id"
        )
    _x(
        "DELETE FROM budget_periods b USING period_map m "
        "WHERE m.old_id = b.id AND m.old_id <> m.new_id"
    )
    op.create_unique_constraint(
        op.f("budget_periods_period_start_key"), "budget_periods", ["period_start"]
    )
    op.drop_constraint(op.f("budget_periods_page_id_fkey"), "budget_periods", type_="foreignkey")
    op.drop_column("budget_periods", "page_id")

    op.add_column("reconciliations", sa.Column("period_id", sa.BigInteger(), nullable=True))
    _x(
        "UPDATE reconciliations r SET period_id = b.id FROM budget_periods b "
        "WHERE b.period_start = r.period_start"
    )
    _x("DELETE FROM reconciliations WHERE period_id IS NULL")
    op.alter_column("reconciliations", "period_id", nullable=False)
    op.create_foreign_key(
        op.f("reconciliations_period_id_fkey"), "reconciliations", "budget_periods",
        ["period_id"], ["id"],
    )  # fmt: skip
    op.drop_column("reconciliations", "period_start")

    # Labels: the kept Page's IDs go back on the definitions.
    op.add_column("label_definitions", sa.Column("graph_label_id", sa.Text(), nullable=True))
    _x(
        "UPDATE label_definitions d SET graph_label_id = l.graph_label_id FROM page_labels l "
        "WHERE l.label_key = d.key AND l.page_id = :keep",
        keep=keep,
    )

    # Button payloads are a derived lookup: other Pages' rows can go.
    _x("DELETE FROM button_payloads WHERE page_id IS DISTINCT FROM CAST(:keep AS text)", keep=keep)
    op.drop_constraint(op.f("button_payloads_page_id_fkey"), "button_payloads", type_="foreignkey")
    op.drop_constraint(op.f("button_payloads_pkey"), "button_payloads", type_="primary")
    op.drop_column("button_payloads", "page_id")
    op.create_primary_key(op.f("button_payloads_pkey"), "button_payloads", ["payload"])

    # Messages of other Pages keep a renamed key, so keys are unique again.
    _x(
        "UPDATE messages SET key = key || '@' || page_id "
        "WHERE page_id IS DISTINCT FROM CAST(:keep AS text)",
        keep=keep,
    )
    op.drop_constraint(op.f("messages_page_id_key_key"), "messages", type_="unique")
    op.drop_constraint(op.f("messages_page_id_fkey"), "messages", type_="foreignkey")
    op.drop_column("messages", "page_id")
    op.create_unique_constraint(op.f("messages_key_key"), "messages", ["key"])

    op.drop_table("page_labels")
    op.drop_table("pages")
    op.drop_table("languages")
