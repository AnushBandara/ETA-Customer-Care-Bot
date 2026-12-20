"""The models declare the design §6 schema. Compiled for PostgreSQL, no database needed.

The integration tests (test_schema.py) check the same rules against a real database.
"""

import pytest
from sqlalchemy import BigInteger, Integer
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

import app.db.models  # noqa: F401  registers every table
from app.db.base import Base

PUBLIC_TABLES = {
    "conversations", "events",
    "messages", "message_versions", "message_triggers", "button_payloads",
    "allowed_link_domains", "sensitive_terms",
    "decisions", "outbound_messages", "review_items",
    "jobs",
    "handoffs", "label_definitions", "contact_labels", "milestones",
    "budget_periods", "model_attempts", "model_prices", "cap_changes", "reconciliations",
    "automation_blockers",
    "languages", "pages", "page_labels", "telegram_connections", "fbweb_commands",
    "media_files", "page_media",  # §27
    "users", "sessions", "login_attempts", "audit_log", "settings", "heartbeats", "alerts",
}  # fmt: skip
EVAL_TABLES = {"eval.cases", "eval.runs", "eval.results"}

TABLES = Base.metadata.tables


def ddl(name: str) -> str:
    return str(CreateTable(TABLES[name]).compile(dialect=postgresql.dialect()))


def index_ddl(table: str, index: str) -> str:
    (idx,) = [i for i in TABLES[table].indexes if i.name == index]
    return str(CreateIndex(idx).compile(dialect=postgresql.dialect()))


def test_every_design_table_and_nothing_else():
    assert set(TABLES) == PUBLIC_TABLES | EVAL_TABLES


@pytest.mark.parametrize(
    ("table", "index", "sql"),
    [
        ("handoffs", "one_open_handoff", "CREATE UNIQUE INDEX one_open_handoff ON handoffs "
         "(conversation_id) WHERE status = 'open'"),
        ("automation_blockers", "one_active_blocker_per_kind", "CREATE UNIQUE INDEX "
         "one_active_blocker_per_kind ON automation_blockers (kind, coalesce(page_id, '')) "
         "WHERE resolved_at IS NULL"),
        ("jobs", "jobs_due", "CREATE INDEX jobs_due ON jobs (due_at) WHERE status = 'pending'"),
        ("jobs", "jobs_claim", "CREATE INDEX jobs_claim ON jobs (claimed_until) "
         "WHERE status = 'claimed'"),
        ("review_items", "review_open", "CREATE INDEX review_open ON review_items (created_at) "
         "WHERE status = 'open'"),
        ("outbound_messages", "outbound_status", "CREATE INDEX outbound_status ON "
         "outbound_messages (status) WHERE status IN ('dispatching','uncertain')"),
        ("events", "events_conv_ts", "CREATE INDEX events_conv_ts ON events "
         "(conversation_id, meta_ts)"),
        ("login_attempts", "login_attempts_key_at", "CREATE INDEX login_attempts_key_at "
         "ON login_attempts (key, at)"),
        ("telegram_connections", "telegram_connections_page", "CREATE INDEX "
         "telegram_connections_page ON telegram_connections (page_id)"),
    ],
)  # fmt: skip
def test_indexes(table, index, sql):
    assert index_ddl(table, index) == sql


@pytest.mark.parametrize(
    ("table", "fragment"),
    [
        ("conversations", "CONSTRAINT conversations_page_id_psid_key UNIQUE (page_id, psid)"),
        ("conversations", "FOREIGN KEY(language) REFERENCES languages (code)"),
        ("conversations", "FOREIGN KEY(page_id) REFERENCES pages (id)"),
        ("messages", "CONSTRAINT messages_page_id_key_key UNIQUE (page_id, key)"),
        ("button_payloads", "PRIMARY KEY (page_id, payload)"),
        ("page_labels", "PRIMARY KEY (page_id, label_key)"),
        ("pages", "CHECK (status IN ('active','removed'))"),
        ("pages", "CHECK (channel IN ('messenger','telegram','fbweb'))"),
        ("pages", "CHECK (fbweb_mode IN ('off','test','live'))"),
        ("pages", "fbweb_mode TEXT DEFAULT 'off' NOT NULL"),
        ("fbweb_commands", "FOREIGN KEY(page_id) REFERENCES pages (id)"),
        ("fbweb_commands", "status TEXT DEFAULT 'waiting' NOT NULL"),
        ("fbweb_commands", "deadline TIMESTAMP WITH TIME ZONE NOT NULL"),
        ("pages", "channel TEXT DEFAULT 'messenger' NOT NULL"),
        ("telegram_connections", "CHECK (status IN ('waiting','approved','ignored'))"),
        ("telegram_connections", "FOREIGN KEY(page_id) REFERENCES pages (id)"),
        ("pages", "languages TEXT[] DEFAULT '{si,si-Latn,en}' NOT NULL"),
        ("pages", "token_encrypted BYTEA"),
        ("automation_blockers", "FOREIGN KEY(page_id) REFERENCES pages (id)"),
        ("conversations", "ownership TEXT DEFAULT 'bot' NOT NULL"),
        ("events", "CONSTRAINT events_page_id_source_key_key UNIQUE (page_id, source_key)"),
        ("events", "attachment_types TEXT[]"),
        ("decisions", "CONSTRAINT decisions_trigger_event_id_key UNIQUE (trigger_event_id)"),
        ("outbound_messages", "CONSTRAINT outbound_messages_decision_id_key UNIQUE (decision_id)"),
        ("review_items", "CONSTRAINT review_items_outbound_id_key UNIQUE (outbound_id)"),
        ("jobs", "CONSTRAINT jobs_idempotency_key_key UNIQUE (idempotency_key)"),
        ("message_versions", "CONSTRAINT message_versions_message_id_version_key UNIQUE"),
        ("message_versions", "buttons JSONB DEFAULT '[]' NOT NULL"),
        ("message_versions", "links TEXT[] DEFAULT '{}' NOT NULL"),
        (
            "message_triggers",
            "CONSTRAINT message_triggers_phrase_key UNIQUE NULLS NOT DISTINCT "
            "(normalized_phrase, message_id, language, after_message_id)",
        ),  # fmt: skip
        ("contact_labels", "PRIMARY KEY (conversation_id, label_key)"),
        ("milestones", "PRIMARY KEY (conversation_id, kind)"),
        ("model_attempts", "request_id UUID NOT NULL"),
        ("model_attempts", "CONSTRAINT model_attempts_request_id_key UNIQUE (request_id)"),
        (
            "budget_periods",
            "CONSTRAINT budget_periods_page_id_period_start_key UNIQUE (page_id, period_start)",
        ),
        ("sessions", "token_hash BYTEA NOT NULL"),
        ("settings", "value JSONB NOT NULL"),
        ("eval.results", "FOREIGN KEY(run_id) REFERENCES eval.runs (id)"),
    ],
)
def test_constraints_and_defaults(table, fragment):
    assert fragment in ddl(table)


def test_ids_are_bigint_identity_and_times_are_utc():
    for table in TABLES.values():
        # keyed by the Meta Page ID or Telegram's connection ID, both text (§26.1, §32.4)
        if table.name in {"pages", "telegram_connections"}:
            assert str(table.c.id.type) == "TEXT"
        elif "id" in table.c and table.c.id.primary_key:
            assert isinstance(table.c.id.type, BigInteger), table.name
            assert table.c.id.identity is not None and table.c.id.identity.always, table.name
        for column in table.c:
            if column.type.__class__.__name__ == "TIMESTAMP":
                assert column.type.timezone, f"{table.name}.{column.name}"


def test_design_int_columns_stay_integer():
    for name in ["message_versions.version", "jobs.attempts", "contact_labels.attempts",
                 "model_attempts.tokens_in", "model_attempts.tokens_out",
                 "message_triggers.window_min"]:  # fmt: skip
        table, column = name.split(".")
        assert isinstance(TABLES[table].c[column].type, Integer)
        assert not isinstance(TABLES[table].c[column].type, BigInteger)


def test_money_is_bigint_micro_usd():
    money = [c for t in TABLES.values() for c in t.c if c.name.endswith("_micro")]
    assert len(money) >= 10
    assert all(isinstance(c.type, BigInteger) for c in money)


def test_updated_at_changes_on_orm_update():
    for table in ["conversations", "jobs", "contact_labels", "settings"]:
        assert TABLES[table].c.updated_at.onupdate is not None, table
    assert TABLES["conversations"].c.created_at.onupdate is None


def test_include_name_limits_autogenerate_to_our_schemas():
    from app.db.base import include_name

    assert include_name(None, "schema", {})
    assert include_name("eval", "schema", {})
    assert not include_name("other", "schema", {})
    assert include_name("anything", "table", {})


def test_no_foreign_key_from_eval_into_live_tables():
    for name in EVAL_TABLES:
        for fk in TABLES[name].foreign_keys:
            assert fk.column.table.schema == "eval"
