"""Telegram webhook intake against the real database (design §32.5, plan S28.3)."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db.session import get_engine
from app.jobs import tasks
from app.telegram import connections
from app.webhook import main
from app.webhook.main import MAX_BODY, TELEGRAM_PATH, app
from tests.support import telegram as tg

client = TestClient(app)
CUSTOMER = 500000001


def sql(statement: str, **params):
    with get_engine().begin() as conn:
        return conn.execute(text(statement), params)


def clean_all():
    convs = "SELECT id FROM conversations WHERE page_id = :p"
    sql(
        "DELETE FROM audit_log WHERE target_type = 'handoff' AND target_id IN "
        "(SELECT h.id::text FROM handoffs h JOIN conversations c ON c.id = h.conversation_id "
        "WHERE c.page_id = :p)",
        p=tg.PAGE_ID,
    )
    for table in ("jobs", "handoffs", "events"):
        sql(f"DELETE FROM {table} WHERE conversation_id IN ({convs})", p=tg.PAGE_ID)  # noqa: S608
    sql("DELETE FROM conversations WHERE page_id = :p", p=tg.PAGE_ID)
    sql("DELETE FROM telegram_connections")
    sql("DELETE FROM pages WHERE id = :p", p=tg.PAGE_ID)
    connections.forget_approved()


@pytest.fixture(autouse=True)
def clean():
    clean_all()
    yield
    clean_all()


@pytest.fixture(autouse=True)
def published(monkeypatch):
    calls = []
    monkeypatch.setattr(tasks, "publish", lambda *args: calls.append(args) or True)
    return calls


@pytest.fixture
def approved():
    sql("INSERT INTO pages (id, name, channel) VALUES (:p, 'Shop', 'telegram')", p=tg.PAGE_ID)
    sql(
        "INSERT INTO telegram_connections (id, user_id, account_name, is_enabled, status, "
        "page_id) VALUES (:c, :u, 'Shop Owner', true, 'approved', :p)",
        c=tg.CONNECTION, u=tg.OWNER, p=tg.PAGE_ID,
    )  # fmt: skip
    connections.forget_approved()


def post(update, secret=tg.TEST_WEBHOOK_SECRET):
    return client.post(TELEGRAM_PATH, json=update, headers=tg.headers(secret))


def events():
    return sql(
        "SELECT e.* FROM events e JOIN conversations c ON c.id = e.conversation_id "
        "WHERE c.page_id = :p ORDER BY e.id",
        p=tg.PAGE_ID,
    ).all()


def count(table: str) -> int:
    return sql(f"SELECT count(*) FROM {table}").scalar()  # noqa: S608


# --- rejections -----------------------------------------------------------------------------


def test_off_without_a_customer_bot(monkeypatch):
    monkeypatch.setattr(main, "get_settings", lambda: SimpleNamespace(telegram_customer_on=False))
    assert post(tg.connection()).status_code == 404
    assert count("telegram_connections") == 0


def test_wrong_or_missing_secret_saves_nothing(approved):
    assert post(tg.message(CUSTOMER), secret="wrong").status_code == 401
    assert client.post(TELEGRAM_PATH, json=tg.message(CUSTOMER)).status_code == 401
    assert post(tg.connection(cid="other"), secret="").status_code == 401
    assert (events(), count("telegram_connections")) == ([], 1)


def test_body_over_limit():
    raw = b"x" * (MAX_BODY + 1)
    assert client.post(TELEGRAM_PATH, content=raw, headers=tg.headers()).status_code == 413


@pytest.mark.parametrize("raw", [b"not json", b'{"no": "update"}'])
def test_unreadable_update_is_dropped_without_a_retry(raw):
    assert client.post(TELEGRAM_PATH, content=raw, headers=tg.headers()).status_code == 200
    assert events() == []


# --- connections ----------------------------------------------------------------------------


def test_connection_is_saved_waiting_and_updated_without_changing_status():
    assert post(tg.connection()).status_code == 200
    row = sql("SELECT * FROM telegram_connections").one()
    assert (row.id, row.user_id, row.account_name, row.username, row.status, row.is_enabled) == (
        tg.CONNECTION, tg.OWNER, "Shop Owner", "shop_owner", "waiting", True)  # fmt: skip
    assert row.rights == {"can_reply": True, "can_read_messages": True}
    sql("UPDATE telegram_connections SET status = 'ignored'")
    assert post(tg.connection(enabled=False)).status_code == 200
    row = sql("SELECT * FROM telegram_connections").one()
    assert (row.status, row.is_enabled, row.rights) == ("ignored", False, {})


def test_messages_of_a_waiting_connection_are_not_saved(published):
    post(tg.connection())
    assert post(tg.message(CUSTOMER)).status_code == 200
    assert (events(), count("conversations WHERE page_id = 'tg:700000001'")) == ([], 0)
    assert published == []


# --- messages -------------------------------------------------------------------------------


def test_customer_text_is_saved_with_the_name_and_a_decide_job(approved, published):
    update = tg.message(CUSTOMER, text="hi")
    assert post(update).status_code == 200
    (ev,) = events()
    msg_id = update["business_message"]["message_id"]
    assert (ev.kind, ev.text, ev.actionable, ev.source_key, ev.mid) == (
        "text", "hi", True, f"tg:{CUSTOMER}:{msg_id}", str(msg_id))  # fmt: skip
    conv = sql("SELECT * FROM conversations WHERE page_id = :p", p=tg.PAGE_ID).one()
    assert (conv.psid, conv.first_name) == (str(CUSTOMER), "Nimal")
    assert conv.first_name_at is not None
    kinds = sql("SELECT kind FROM jobs WHERE conversation_id = :c", c=conv.id).scalars().all()
    assert kinds == ["decide"]  # no profile lookup for Telegram
    assert len(published) == 1

    assert post(update).status_code == 200  # Telegram resends: saved once
    assert len(events()) == 1


def test_staff_message_takes_the_chat_over(approved):
    post(tg.message(CUSTOMER))
    post(tg.message(CUSTOMER, sender=tg.OWNER, text="I will help"))
    assert [e.kind for e in events()] == ["text", "echo_staff"]
    handoff = sql("SELECT reasons, status FROM handoffs").one()
    assert ("STAFF_TAKEOVER" in handoff.reasons, handoff.status) == (True, "open")
    conv = sql("SELECT first_name FROM conversations WHERE page_id = :p", p=tg.PAGE_ID).one()
    assert conv.first_name == "Nimal"  # the owner's name is never stored as the customer's


def test_button_tap_is_answered_in_the_response(approved):
    update = tg.callback(CUSTOMER, "BTN:deposit")
    response = post(update)
    assert response.status_code == 200
    assert response.json() == {
        "method": "answerCallbackQuery",
        "callback_query_id": update["callback_query"]["id"],
    }
    (ev,) = events()
    assert (ev.kind, ev.payload) == ("quick_reply", "BTN:deposit")


def test_edits_and_deletions_are_ignored(approved):
    edit = {"update_id": 1, "edited_business_message": tg.message(CUSTOMER)["business_message"]}
    assert post(edit).status_code == 200
    assert post({"update_id": 2, "deleted_business_messages": {}}).status_code == 200
    assert events() == []


def test_database_trouble_asks_telegram_to_retry(approved, monkeypatch):
    def down(*_):
        raise RuntimeError("database down")

    monkeypatch.setattr(main, "approved_connections", down)
    assert post(tg.message(CUSTOMER)).status_code == 503
    monkeypatch.setattr(main, "save_connection", down)
    assert post(tg.connection()).status_code == 503
    monkeypatch.setattr(main, "approved_connections", lambda *_: connections.approved_connections())
    monkeypatch.setattr(main, "ingest_batch", lambda _events: False)
    assert post(tg.message(CUSTOMER)).status_code == 503


def test_approved_list_is_cached_and_reloaded_for_an_unknown_id(approved, monkeypatch):
    first = connections.approved_connections()
    assert first[tg.CONNECTION].page_id == tg.PAGE_ID
    sql("UPDATE telegram_connections SET status = 'ignored'")
    assert connections.approved_connections([tg.CONNECTION]) is first  # still cached
    monkeypatch.setattr(connections, "UNKNOWN_RELOAD_SECONDS", 0.0)
    assert connections.approved_connections(["other"]) == {}  # unknown id: reloaded


def test_removed_page_stops_its_connection(approved):
    sql("UPDATE pages SET status = 'removed' WHERE id = :p", p=tg.PAGE_ID)
    connections.forget_approved()
    assert post(tg.message(CUSTOMER)).status_code == 200
    assert events() == []
