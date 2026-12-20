"""The migrated schema enforces the design §6 identity rules and holds the seed rows."""

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

import app.db.models  # noqa: F401  registers every table
from app.db.base import Base, include_name
from app.db.session import get_engine
from tests.integration.conftest import alembic_config
from tests.support.webhook import TEST_PAGE_ID

P = TEST_PAGE_ID  # the first Page, created by migration 0007 from META_PAGE_ID


def table_names() -> set[str]:
    insp = inspect(get_engine())
    return {*insp.get_table_names(), *(f"eval.{t}" for t in insp.get_table_names("eval"))}


def test_migrate_down_and_up_again():
    config = alembic_config()
    command.downgrade(config, "base")
    assert table_names() == {"alembic_version"}
    assert not inspect(get_engine()).has_schema("eval")
    command.upgrade(config, "head")
    assert table_names() == set(Base.metadata.tables) | {"alembic_version"}


def test_seed_downgrade_keeps_later_no_cap_rows():
    config = alembic_config()
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO automation_blockers (kind, details, resolved_at) "
                "VALUES ('NO_CAP', 'cap set to 0', now())"
            )
        )
    command.downgrade(config, "0001")
    try:
        with get_engine().connect() as conn:
            rows = conn.execute(text("SELECT kind, details FROM automation_blockers")).all()
        assert [tuple(r) for r in rows] == [("NO_CAP", "cap set to 0")]
    finally:
        with get_engine().begin() as conn:
            conn.execute(text("DELETE FROM automation_blockers"))
        command.upgrade(config, "head")


def test_models_match_migrations():
    with get_engine().connect() as conn:
        context = MigrationContext.configure(
            conn,
            opts={
                "include_schemas": True,
                "include_name": include_name,
                "compare_server_default": True,
            },
        )
        assert compare_metadata(context, Base.metadata) == []


@pytest.fixture
def db():
    """A connection whose work is rolled back after the test."""
    with get_engine().connect() as conn:
        tx = conn.begin()
        yield conn
        tx.rollback()


def insert(db, sql: str, **params) -> int:
    return db.execute(text(sql + " RETURNING id"), params).scalar_one()


def violates(db, sql: str, **params) -> bool:
    try:
        with db.begin_nested():
            db.execute(text(sql), params)
    except IntegrityError:
        return True
    return False


@pytest.fixture
def conv(db):
    return insert(db, "INSERT INTO conversations (page_id, psid) VALUES (:p, 'u1')", p=P)


@pytest.fixture
def event(db, conv):
    return insert(
        db,
        "INSERT INTO events (page_id, source_key, conversation_id, kind, direction, meta_ts) "
        "VALUES (:p, 'm1', :c, 'text', 'in', now())",
        c=conv,
        p=P,
    )


@pytest.fixture
def user(db):
    return insert(
        db,
        "INSERT INTO users (email, name, role, password_hash) "
        "VALUES ('a@example.test', 'A', 'admin', 'x')",
    )


@pytest.fixture
def decision(db, conv, event):
    return insert(
        db,
        "INSERT INTO decisions (conversation_id, trigger_event_id, revision, path, status) "
        "VALUES (:c, :e, 1, 'rule', 'selected')",
        c=conv,
        e=event,
    )


@pytest.fixture
def message(db, user):
    return insert(
        db, "INSERT INTO messages (page_id, key, name, created_by) VALUES (:p, 'K', 'K', :u)",
        u=user, p=P,
    )  # fmt: skip


def test_conversation_unique_per_page_and_psid(db, conv):
    db.execute(text("INSERT INTO pages (id, name) VALUES ('p2', 'Two')"))
    sql = "INSERT INTO conversations (page_id, psid) VALUES (:p, 'u1')"
    assert violates(db, sql, p=P)
    assert not violates(db, sql, p="p2")  # the same person on another Page


def test_duplicate_event_source_key_fails(db, conv, event):
    sql = (
        "INSERT INTO events (page_id, source_key, conversation_id, kind, direction, meta_ts) "
        "VALUES (:p, 'm1', :c, 'text', 'in', now())"
    )
    assert violates(db, sql, p=P, c=conv)
    assert not violates(db, sql, p="p2", c=conv)


def test_one_open_handoff_per_conversation(db, conv):
    sql = (
        "INSERT INTO handoffs (conversation_id, status, primary_reason, reasons) "
        "VALUES (:c, :s, 'NO_MATCH', ARRAY['NO_MATCH'])"
    )
    assert not violates(db, sql, c=conv, s="resolved")
    assert not violates(db, sql, c=conv, s="open")
    assert violates(db, sql, c=conv, s="open")
    assert not violates(db, sql, c=conv, s="resolved")


def test_one_active_blocker_per_kind_and_scope(db):
    # The first Page already has an active NO_CAP blocker (moved there by migration 0007).
    sql = "INSERT INTO automation_blockers (kind, page_id, resolved_at) VALUES (:k, :p, :r)"
    assert violates(db, sql, k="NO_CAP", p=P, r=None)
    assert not violates(db, sql, k="NO_CAP", p=P, r="2026-11-01T00:00:00Z")
    # One for every Page and one for a Page can both be active (design §26.6).
    assert not violates(db, sql, k="MANUAL_PAUSE", p=None, r=None)
    assert violates(db, sql, k="MANUAL_PAUSE", p=None, r=None)
    assert not violates(db, sql, k="MANUAL_PAUSE", p=P, r=None)
    assert violates(db, sql, k="MANUAL_PAUSE", p=P, r=None)
    assert violates(db, sql, k="MANUAL_PAUSE", p="no-such-page", r=None)  # foreign key


def test_message_keys_are_unique_per_page(db, message):
    db.execute(text("INSERT INTO pages (id, name) VALUES ('p2', 'Two')"))
    sql = "INSERT INTO messages (page_id, key, name) VALUES (:p, 'K', 'K')"
    assert violates(db, sql, p=P)  # the fixture's K on the first Page
    assert not violates(db, sql, p="p2")  # the same key on another Page
    assert violates(db, sql, p="nowhere")


def test_button_payloads_are_unique_per_page(db, message):
    db.execute(text("INSERT INTO pages (id, name) VALUES ('p2', 'Two')"))
    other = insert(db, "INSERT INTO messages (page_id, key, name) VALUES ('p2', 'K', 'K')")
    sql = "INSERT INTO button_payloads (page_id, payload, message_id) VALUES (:p, 'BTN:A', :m)"
    assert not violates(db, sql, p=P, m=message)
    assert violates(db, sql, p=P, m=message)
    assert not violates(db, sql, p="p2", m=other)


def test_one_decision_per_event(db, conv, event, decision):
    sql = (
        "INSERT INTO decisions (conversation_id, trigger_event_id, revision, path, status) "
        "VALUES (:c, :e, 2, 'handoff', 'handed_off')"
    )
    assert violates(db, sql, c=conv, e=event)


def test_one_outbound_per_decision_and_one_review_per_outbound(db, conv, decision, message):
    sql = (
        "INSERT INTO outbound_messages (decision_id, conversation_id, message_id, status) "
        "VALUES (:d, :c, :m, 'queued')"
    )
    assert not violates(db, sql, d=decision, c=conv, m=message)
    assert violates(db, sql, d=decision, c=conv, m=message)

    outbound = db.execute(text("SELECT id FROM outbound_messages")).scalar_one()
    review = "INSERT INTO review_items (outbound_id) VALUES (:o)"
    assert not violates(db, review, o=outbound)
    assert violates(db, review, o=outbound)


def test_trigger_phrase_unique_per_message_language_and_context(db, user, message):
    other = insert(db, "INSERT INTO messages (page_id, key, name) VALUES (:p, 'K2', 'K2')", p=P)
    sql = (
        "INSERT INTO message_triggers (normalized_phrase, language, message_id, after_message_id) "
        "VALUES ('ow', :lang, :m, :after)"
    )
    assert not violates(db, sql, lang=None, m=message, after=None)
    assert violates(db, sql, lang=None, m=message, after=None)  # nulls count as equal
    assert not violates(db, sql, lang="si-Latn", m=message, after=None)
    assert not violates(db, sql, lang="si-Latn", m=message, after=other)
    assert violates(db, sql, lang="si-Latn", m=message, after=other)


def test_tg_read_job_kind_allowed(db):
    sql = "INSERT INTO jobs (kind, queue, idempotency_key) VALUES ('tg_read', 's', 'tg_read:1')"
    assert not violates(db, sql)


def test_fbweb_page_and_command_allowed(db):
    db.execute(text("INSERT INTO pages (id, name, channel) VALUES ('fbweb:9', 'B', 'fbweb')"))
    row = db.execute(text("SELECT fbweb_mode FROM pages WHERE id = 'fbweb:9'")).one()
    assert row.fbweb_mode == "off"
    db.execute(
        text(
            "INSERT INTO fbweb_commands (page_id, kind, payload, deadline) "
            "VALUES ('fbweb:9', 'send_text', '{\"psid\": \"1\"}', now())"
        )
    )
    cmd = db.execute(text("SELECT status, attempts FROM fbweb_commands")).one()
    assert (cmd.status, cmd.attempts) == ("waiting", 0)


def test_job_idempotency_key_unique(db):
    sql = "INSERT INTO jobs (kind, queue, idempotency_key) VALUES ('decide', 'inbound', 'decide:1')"
    assert not violates(db, sql)
    assert violates(db, sql)


@pytest.mark.parametrize(
    "sql",
    [
        f"INSERT INTO conversations (page_id, psid, language) VALUES ('{P}', 'x', 'fr')",  # noqa: S608
        f"INSERT INTO conversations (page_id, psid, ownership) VALUES ('{P}', 'x', 'robot')",  # noqa: S608
        "INSERT INTO conversations (page_id, psid) VALUES ('not-a-page', 'x')",
        "INSERT INTO pages (id, name, status) VALUES ('p9', 'P', 'paused')",
        "INSERT INTO pages (id, name, channel) VALUES ('p9', 'P', 'whatsapp')",
        "INSERT INTO telegram_connections (id, user_id, account_name, is_enabled, status) "
        "VALUES ('c1', 1, 'A', true, 'maybe')",
        "INSERT INTO pages (id, name, fbweb_mode) VALUES ('p9', 'P', 'auto')",
        f"INSERT INTO fbweb_commands (page_id, kind, payload, deadline) "  # noqa: S608
        f"VALUES ('{P}', 'dance', '{{}}', now())",
        f"INSERT INTO fbweb_commands (page_id, kind, payload, deadline, status) "  # noqa: S608
        f"VALUES ('{P}', 'send_text', '{{}}', now(), 'lost')",
        "INSERT INTO jobs (kind, queue, idempotency_key) VALUES ('other', 'q', 'k')",
        "INSERT INTO users (email, name, role, password_hash) VALUES ('b@x', 'B', 'boss', 'x')",
        "INSERT INTO eval.runs (route) VALUES ('magic')",
    ],
)
def test_check_constraints(db, sql):
    assert violates(db, sql)


def test_defaults(db, conv, event):
    row = db.execute(
        text("SELECT ownership, revision, pending_attachment FROM conversations WHERE id = :c"),
        {"c": conv},
    ).one()
    assert tuple(row) == ("bot", 0, False)
    job = insert(db, "INSERT INTO jobs (kind, queue, idempotency_key) VALUES ('send', 's', 'k')")
    status, attempts = db.execute(
        text("SELECT status, attempts FROM jobs WHERE id = :j"), {"j": job}
    ).one()
    assert (status, attempts) == ("pending", 0)


def test_seed_rows(db):
    settings = dict(db.execute(text("SELECT key, value FROM settings")).all())
    assert settings["reply_deadline_seconds"] == 300
    assert settings["review_mode"] == "all"
    assert settings["retention_days_text"] is None  # stored as JSON null
    assert len(settings) == 11

    labels = dict(db.execute(text("SELECT key, enabled FROM label_definitions")).all())
    assert len(labels) == 5
    assert labels["CONVERTED"] is False
    assert all(enabled for key, enabled in labels.items() if key != "CONVERTED")

    active = db.execute(
        text("SELECT kind FROM automation_blockers WHERE resolved_at IS NULL")
    ).scalars()
    assert list(active) == ["NO_CAP"]

    period = db.execute(
        text(
            "SELECT period_start = date_trunc('month', now() AT TIME ZONE 'UTC') "
            "AT TIME ZONE 'UTC', period_end - period_start, cap_micro FROM budget_periods"
        )
    ).one()
    assert period[0] is True
    assert period[1].days in (28, 29, 30, 31)
    assert period[2] == 0

    topics = set(db.execute(text("SELECT DISTINCT topic FROM sensitive_terms")).scalars())
    assert {"human", "payment", "withdrawal", "age"} <= topics
