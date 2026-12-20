"""Helpers for integration tests that drive the whole flow: signed webhook, decide, send.

Everything uses the test Page (or Pages a test adds) and messages whose keys start with
`T_`, and `cleaned()` removes them again. Jobs run with run_job, as a worker would.
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.budget.periods import current_period
from app.db.models.pages import Page
from app.db.session import get_engine, transaction
from app.jobs import tasks
from app.jobs.celery_app import app as celery_app
from app.messages import versions
from app.webhook.main import PATH, app
from tests.support import webhook as wh

# Register every job handler, as a worker does at start-up (its Celery `include` list).
celery_app.loader.import_default_modules()

PAGE = wh.TEST_PAGE_ID
EMAIL = "admin@flow.test"
MINE = "SELECT id FROM messages WHERE key LIKE 'T\\_%'"
client = TestClient(app)


def sql(statement: str, **params):
    with get_engine().begin() as conn:
        return conn.execute(text(statement), params)


@contextmanager
def cleaned() -> Iterator[None]:
    """Run with no active blocker and budget to spare, then remove the test rows and restore
    the blockers and the budget periods."""
    blockers = sql("SELECT id FROM automation_blockers WHERE resolved_at IS NULL").scalars().all()
    sql("UPDATE automation_blockers SET resolved_at = now() WHERE resolved_at IS NULL")
    last = {table: _max_id(table) for table in BUDGET_TABLES}
    pages_before = set(sql("SELECT id FROM pages").scalars())
    page_row = sql(f"SELECT {PAGE_FIELDS} FROM pages WHERE id = :p", p=PAGE).mappings().one()  # noqa: S608
    with transaction() as session:  # the test Page's period for this month exists
        current_period(session, PAGE)
    periods = sql("SELECT * FROM budget_periods").mappings().all()
    # A cap of 0 or a full budget stops every reply (BUD-01, BUD-05). Tests start with room.
    sql("UPDATE budget_periods SET cap_micro = :c, settled_micro = 0, reserved_micro = 0",
        c=FLOW_CAP)  # fmt: skip
    try:
        yield
    finally:
        # Every row these tables gained during the test. Audit rows first: they point to users.
        sql("DELETE FROM audit_log WHERE id > :i", i=last["audit_log"])
        sql(
            "DELETE FROM jobs WHERE kind = 'blocker_handoff' AND ref_id > :i",
            i=last["automation_blockers"],
        )
        for table in BUDGET_TABLES[1:]:
            sql(f"DELETE FROM {table} WHERE id > :i", i=last[table])  # noqa: S608
        sql("DELETE FROM model_prices WHERE price_version LIKE 'test%'")
        for period in periods:
            sql(
                "UPDATE budget_periods SET period_start = :period_start, period_end = "
                ":period_end, cap_micro = :cap_micro, settled_micro = "
                ":settled_micro, reserved_micro = :reserved_micro WHERE id = :id",
                **period,
            )
        added = sorted(set(sql("SELECT id FROM pages").scalars()) - pages_before)
        mine = [PAGE, *added]
        convs = "SELECT id FROM conversations WHERE page_id = ANY(:p)"
        sql(
            "DELETE FROM review_items r USING outbound_messages o, conversations c "
            "WHERE o.id = r.outbound_id AND c.id = o.conversation_id AND c.page_id = ANY(:p)",
            p=mine,
        )
        sql("DELETE FROM fbweb_commands WHERE page_id = ANY(:p)", p=mine)
        for table in (
            "milestones",
            "jobs",
            "contact_labels",
            "handoffs",
            "outbound_messages",
            "decisions",
            "events",
        ):
            sql(f"DELETE FROM {table} WHERE conversation_id IN ({convs})", p=mine)  # noqa: S608
        sql("DELETE FROM conversations WHERE page_id = ANY(:p)", p=mine)
        for table in ("message_triggers", "button_payloads"):
            sql(f"DELETE FROM {table} WHERE message_id IN ({MINE})")  # noqa: S608
        sql("UPDATE messages SET current_version_id = NULL WHERE key LIKE 'T\\_%'")
        sql(f"DELETE FROM message_versions WHERE message_id IN ({MINE})")  # noqa: S608
        sql("DELETE FROM messages WHERE key LIKE 'T\\_%'")
        sql("DELETE FROM allowed_link_domains WHERE domain LIKE '%.test'")
        sql("DELETE FROM page_labels WHERE page_id = ANY(:p)", p=added)
        sql("DELETE FROM page_media WHERE page_id = ANY(:p)", p=mine)
        sql("DELETE FROM telegram_connections")
        sql("DELETE FROM pages WHERE id = ANY(:p)", p=added)
        sql("DELETE FROM languages WHERE NOT builtin")
        sql(
            "UPDATE pages SET status = :status, languages = :languages, model_languages = "
            ":model_languages, translate_languages = :translate_languages, "
            "language_detector = :language_detector, default_language = :default_language, "
            "menu_human_label = :menu_human_label, ice_breakers = "
            "CAST(:ice_breakers AS jsonb), start_message_key = :start_message_key, "
            "token_encrypted = :token_encrypted WHERE id = :id",
            **{**page_row, "ice_breakers": json.dumps(page_row["ice_breakers"])},
        )
        sql("DELETE FROM jobs WHERE kind = 'media_upload'")
        sql(
            "DELETE FROM media_files WHERE uploaded_by IN (SELECT id FROM users WHERE email = :e)",
            e=EMAIL,
        )
        sql("DELETE FROM users WHERE email = :e", e=EMAIL)
        sql("DELETE FROM sensitive_terms WHERE normalized_term LIKE 'zz %'")
        sql("UPDATE automation_blockers SET resolved_at = NULL WHERE id = ANY(:ids)", ids=blockers)


FLOW_CAP = 1_000_000_000  # $1,000
PAGE_FIELDS = (
    "id, status, languages, model_languages, translate_languages, menu_human_label, ice_breakers, "
    "start_message_key, token_encrypted, language_detector, default_language"
)

# Cleaned by id: rows with a higher id than before the test are the test's. The order is
# safe for foreign keys (attempts point to periods).
BUDGET_TABLES = (
    "audit_log",
    "automation_blockers",
    "model_attempts",
    "cap_changes",
    "reconciliations",
    "budget_periods",
)


def _max_id(table: str) -> int:
    return sql(f"SELECT coalesce(max(id), 0) FROM {table}").scalar()  # noqa: S608


def flow_user() -> int:
    return sql(
        "INSERT INTO users (email, name, role, password_hash) VALUES (:e, 'A', 'admin', 'x') "
        "ON CONFLICT (email) DO UPDATE SET name = 'A' RETURNING id",
        e=EMAIL,
    ).scalar()


def add_page(page_id: str, name: str = "Second Page", **fields) -> str:
    """Another connected Page for the test, with a budget to spare (cleaned() removes it)."""
    with transaction() as session:
        session.add(Page(id=page_id, name=name, status="active", **fields))
        session.flush()
        current_period(session, page_id).cap_micro = FLOW_CAP
    return page_id


def make_catalog(specs: dict[str, dict], page_id: str = PAGE) -> dict[str, int]:
    """Create and enable messages `{key: {variants, triggers, buttons}}` on a Page. Returns
    their ids."""
    sql("INSERT INTO allowed_link_domains VALUES ('get.test') ON CONFLICT DO NOTHING")
    user = flow_user()
    ids = {}
    with transaction() as session:
        for key in specs:
            ids[key] = versions.create_message(session, page_id, key, key, user).id
        for key, spec in specs.items():
            data = {"description": "", "model_available": False, "buttons": [], **spec}
            versions.save_version(session, ids[key], data, user)
            versions.enable(session, ids[key], user)
    ids["user"] = user
    return ids


def post(*items, page: str | None = None) -> None:
    """Post items in one signed webhook body. The entry's Page is `page`, or else the
    Page the first item was made for."""
    first = items[0]
    echo = (first.get("message") or {}).get("is_echo")
    page = page or (first["sender"] if echo else first["recipient"])["id"]
    raw, headers = wh.signed(wh.event(*items, page_id=page))
    assert client.post(PATH, content=raw, headers=headers).status_code == 200


def run_jobs(*kinds: str, now: bool = True, pages: tuple[str, ...] = (PAGE,)) -> int:
    """Run pending jobs of these kinds for the test Pages, oldest first, until none is due.

    now=True makes every pending one due first, skipping the debounce and retry waits.
    """
    ran = 0
    for _ in range(20):
        if now:
            sql(
                "UPDATE jobs SET due_at = now() WHERE status = 'pending' AND kind = ANY(:k) "
                "AND conversation_id IN (SELECT id FROM conversations WHERE page_id = ANY(:p))",
                k=list(kinds),
                p=list(pages),
            )
        due = (
            sql(
                "SELECT j.id FROM jobs j JOIN conversations c ON c.id = j.conversation_id "
                "WHERE c.page_id = ANY(:p) AND j.kind = ANY(:k) AND j.status = 'pending' "
                "AND j.due_at <= now() ORDER BY j.id",
                p=list(pages),
                k=list(kinds),
            )
            .scalars()
            .all()
        )
        if not due:
            return ran
        for job_id in due:
            tasks.run_job(job_id)
            ran += 1
    raise AssertionError("jobs kept coming back")


def conv(psid: str = "u1", page: str = PAGE):
    return sql("SELECT * FROM conversations WHERE page_id = :p AND psid = :u", p=page, u=psid).one()


def decisions(psid: str = "u1", page: str = PAGE):
    return sql(
        "SELECT d.*, m.key AS message_key FROM decisions d "
        "JOIN conversations c ON c.id = d.conversation_id "
        "LEFT JOIN messages m ON m.id = d.message_id "
        "WHERE c.page_id = :p AND c.psid = :u ORDER BY d.id",
        p=page,
        u=psid,
    ).all()


def outbound(psid: str = "u1", page: str = PAGE):
    rows = sql(
        "SELECT o.* FROM outbound_messages o JOIN conversations c ON c.id = o.conversation_id "
        "WHERE c.page_id = :p AND c.psid = :u ORDER BY o.id",
        p=page,
        u=psid,
    ).all()
    return rows[-1] if rows else None


def open_handoff_reasons(psid: str = "u1", page: str = PAGE) -> list[str]:
    reasons = sql(
        "SELECT h.reasons FROM handoffs h JOIN conversations c ON c.id = h.conversation_id "
        "WHERE c.page_id = :p AND c.psid = :u AND h.status = 'open'",
        p=page,
        u=psid,
    ).scalar()
    return reasons or []
