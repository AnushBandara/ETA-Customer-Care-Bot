"""Webhook app and ingest batch logic without a database (plan S5.6).

The database behaviour is tested in tests/integration/test_webhook.py.
"""

from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from psycopg.errors import LockNotAvailable
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from app.db.settings import get_int_setting
from app.intake import ingest
from app.webhook import main
from tests.support import webhook as wh

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def connected(monkeypatch):
    """The connected Pages, without a database: only the test Page (design §26.3)."""
    asked = []

    def ids(wanted=()):
        asked.append(list(wanted))
        return frozenset({wh.TEST_PAGE_ID})

    monkeypatch.setattr(main, "connected_ids", ids)
    return asked


@pytest.fixture
def batches(monkeypatch):
    seen = []
    monkeypatch.setattr(main, "ingest_batch", lambda events: seen.append(events) or True)
    return seen


def post(*items, secret=wh.TEST_APP_SECRET):
    raw, headers = wh.signed(wh.event(*items), secret)
    return client.post(main.PATH, content=raw, headers=headers)


# --- webhook app ---------------------------------------------------------------------------


def test_valid_batch_is_ingested(batches):
    assert post(wh.text("u1", "a"), wh.text("u2", "b")).status_code == 200
    [events] = batches
    assert [(e.psid, e.text) for e in events] == [("u1", "a"), ("u2", "b")]


def test_bad_signature_never_reaches_ingest(batches):
    assert post(wh.text("u1", "a"), secret="nope").status_code == 401
    assert batches == []


def test_missing_app_secret_rejects_everything(batches, monkeypatch):
    settings = main.get_settings().model_copy(update={"meta_app_secret": None})
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    assert post(wh.text("u1", "a")).status_code == 401
    assert batches == []


def test_missing_verify_token_refuses_the_challenge(monkeypatch):
    settings = main.get_settings().model_copy(update={"meta_verify_token": None})
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    params = {"hub.mode": "subscribe", "hub.verify_token": "", "hub.challenge": "1"}
    assert client.get(main.PATH, params=params).status_code == 403


def test_oversized_content_length_is_rejected_before_reading(batches, caplog):
    headers = {"Content-Length": str(main.MAX_BODY + 1), "X-Hub-Signature-256": "sha256=x"}
    assert (
        client.post(main.PATH, content=b"x" * (main.MAX_BODY + 1), headers=headers).status_code
        == 413
    )
    assert batches == []
    assert "over" in caplog.text  # a lost batch is never silent


def test_body_at_the_limit_is_read(batches):
    raw = wh.encode(wh.event(wh.text("u1", "a")))
    raw += b" " * (main.MAX_BODY - len(raw))  # JSON allows trailing spaces
    response = client.post(main.PATH, content=raw, headers={"X-Hub-Signature-256": wh.sign(raw)})
    assert response.status_code == 200 and len(batches) == 1


def test_failed_ingest_returns_503(monkeypatch):
    monkeypatch.setattr(main, "ingest_batch", lambda events: False)
    assert post(wh.text("u1", "a")).status_code == 503


def test_only_ignored_events_return_200(batches):
    assert post({"sender": {"id": "u1"}, "recipient": {"id": wh.TEST_PAGE_ID},
                 "timestamp": 1, "delivery": {}}).status_code == 200  # fmt: skip
    assert batches == [[]]


# --- ingest_batch --------------------------------------------------------------------------


@pytest.fixture
def fake_tx(monkeypatch):
    @contextmanager
    def tx():
        yield object()

    monkeypatch.setattr(ingest, "transaction", tx)


def test_permanent_failure_is_logged_and_skipped(fake_tx, monkeypatch, caplog):
    done = []

    def ingest_event(session, ev):
        if ev == "bad":
            raise ValueError("secret customer text")
        done.append(ev)

    monkeypatch.setattr(ingest, "ingest_event", ingest_event)
    # True: Meta must not retry an event that fails the same way every time.
    assert ingest.ingest_batch(["a", "bad", "b"]) is True
    assert done == ["a", "b"]
    [record] = caplog.records
    assert record.levelname == "ERROR" and "ValueError" in record.getMessage()
    assert "secret customer text" not in caplog.text


def test_busy_conversation_retries_but_the_batch_continues(fake_tx, monkeypatch):
    done = []

    def ingest_event(session, ev):
        if ev == "busy":
            raise OperationalError("SELECT", {}, LockNotAvailable("lock timeout"))
        done.append(ev)

    monkeypatch.setattr(ingest, "ingest_event", ingest_event)
    assert ingest.ingest_batch(["a", "busy", "b"]) is False
    assert done == ["a", "b"]


def test_no_free_connection_stops_the_batch(fake_tx, monkeypatch):
    calls = []

    def ingest_event(session, ev):
        calls.append(ev)
        raise PoolTimeout("pool exhausted")

    monkeypatch.setattr(ingest, "ingest_event", ingest_event)
    assert ingest.ingest_batch(["a", "b"]) is False
    assert calls == ["a"]


def test_ingest_batch_stops_when_the_database_is_down(fake_tx, monkeypatch, caplog):
    calls = []

    def ingest_event(session, ev):
        calls.append(ev)
        raise OperationalError("SELECT", {}, Exception("customer text"))

    monkeypatch.setattr(ingest, "ingest_event", ingest_event)
    assert ingest.ingest_batch(["a", "b"]) is False
    assert calls == ["a"]
    assert "customer text" not in caplog.text


def test_ingest_batch_all_ok(fake_tx, monkeypatch):
    monkeypatch.setattr(ingest, "ingest_event", lambda session, ev: [])
    assert ingest.ingest_batch(["a", "b"]) is True
    assert ingest.ingest_batch([]) is True


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, 1500), (3000, 3000), ("2000", 2000), ("1.5s", 1500), ({"a": 1}, 1500), (-5, 0)],
)
def test_debounce_setting(value, expected):
    class Session:
        def scalar(self, statement):
            return value

    assert get_int_setting(Session(), "debounce_ms", ingest.DEFAULT_DEBOUNCE_MS) == expected


def test_entries_of_other_pages_are_dropped_and_their_ids_asked_about(batches, connected):
    raw, headers = wh.signed(wh.event(wh.text("u1", "a", page_id="999"), page_id="999"))
    assert client.post(main.PATH, content=raw, headers=headers).status_code == 200
    assert batches == [[]]  # nothing for a Page that is not connected (MSG-01)
    assert connected[-1] == ["999"]  # so a Page just added is looked up again
