"""Webhook intake against the real database (design §7, plan S5.6, T01)."""

from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from kombu.exceptions import OperationalError as BrokerError
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.db.session import get_engine, transaction
from app.intake import ingest
from app.jobs import sweeper, tasks
from app.meta.parse import to_events
from app.webhook.main import MAX_BODY, PATH, app
from tests.conftest import TEST_VERIFY_TOKEN
from tests.support import webhook as wh

PAGE = wh.TEST_PAGE_ID
REAL_PUBLISH = tasks.publish
client = TestClient(app)


def sql(statement: str, **params):
    with get_engine().begin() as conn:
        return conn.execute(text(statement), params)


@pytest.fixture(autouse=True)
def clean():
    yield
    convs = "SELECT id FROM conversations WHERE page_id = :p"
    sql(
        "DELETE FROM audit_log WHERE target_type = 'handoff' AND target_id IN "
        "(SELECT h.id::text FROM handoffs h JOIN conversations c ON c.id = h.conversation_id "
        "WHERE c.page_id = :p)",
        p=PAGE,
    )
    for table in ("jobs", "contact_labels", "handoffs", "events"):
        sql(f"DELETE FROM {table} WHERE conversation_id IN ({convs})", p=PAGE)  # noqa: S608
    sql("DELETE FROM conversations WHERE page_id = :p", p=PAGE)


@pytest.fixture(autouse=True)
def published(monkeypatch):
    calls = []
    monkeypatch.setattr(tasks, "publish", lambda *args: calls.append(args) or True)
    return calls


def post(*items, secret=wh.TEST_APP_SECRET, page_id=PAGE):
    raw, headers = wh.signed(wh.event(*items, page_id=page_id), secret)
    return client.post(PATH, content=raw, headers=headers)


def post_raw(raw: bytes):
    return client.post(PATH, content=raw, headers={"X-Hub-Signature-256": wh.sign(raw)})


def events(psid="u1"):
    return sql(
        "SELECT e.* FROM events e JOIN conversations c ON c.id = e.conversation_id "
        "WHERE c.page_id = :p AND c.psid = :u ORDER BY e.id",
        p=PAGE,
        u=psid,
    ).all()


def conv(psid="u1"):
    return sql(
        "SELECT * FROM conversations WHERE page_id = :p AND psid = :u", p=PAGE, u=psid
    ).one_or_none()


def jobs(psid="u1"):
    return sql(
        "SELECT j.* FROM jobs j JOIN conversations c ON c.id = j.conversation_id "
        "WHERE c.page_id = :p AND c.psid = :u ORDER BY j.id",
        p=PAGE,
        u=psid,
    ).all()


def count(table: str) -> int:
    return sql(f"SELECT count(*) FROM {table}").scalar()  # noqa: S608


def debounce_seconds(job) -> float:
    return (job.due_at - job.created_at).total_seconds()


# --- verification challenge ----------------------------------------------------------------


def test_challenge_echoes_with_the_right_token():
    params = {"hub.mode": "subscribe", "hub.verify_token": TEST_VERIFY_TOKEN, "hub.challenge": "42"}
    response = client.get(PATH, params=params)
    assert (response.status_code, response.text) == (200, "42")


@pytest.mark.parametrize(
    "params",
    [
        {"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "42"},
        {"hub.mode": "unsubscribe", "hub.verify_token": TEST_VERIFY_TOKEN},
        {},
    ],
)
def test_challenge_refused(params):
    assert client.get(PATH, params=params).status_code == 403


def test_only_the_webhook_path_exists():
    for path in ("/docs", "/redoc", "/openapi.json", "/"):
        assert client.get(path).status_code == 404


# --- POST: rejections ----------------------------------------------------------------------


def test_bad_signature_saves_nothing(published):
    before = (count("events"), count("conversations"), count("jobs"))
    assert post(wh.text("u1", "hi"), secret="wrong").status_code == 401
    raw = wh.encode(wh.event(wh.text("u1", "hi")))
    assert client.post(PATH, content=raw).status_code == 401  # no header
    assert (count("events"), count("conversations"), count("jobs")) == before
    assert published == []


def test_body_over_limit_is_rejected():
    assert post_raw(b"x" * (MAX_BODY + 1)).status_code == 413

    def chunks():  # no Content-Length: the limit applies while reading
        for _ in range(MAX_BODY // 1024 + 1):
            yield b"x" * 1024

    assert client.post(PATH, content=chunks()).status_code == 413


@pytest.mark.parametrize("raw", [b"not json", b'{"object": "user", "entry": []}'])
def test_signed_but_invalid_body(raw):
    assert post_raw(raw).status_code == 400


def test_wrong_page_is_ignored():
    before = count("events")
    assert post(wh.text("u1", "hi", page_id="999"), page_id="999").status_code == 200
    assert count("events") == before


def test_ignored_events_are_acknowledged():
    read = {"sender": {"id": "u1"}, "recipient": {"id": PAGE}, "timestamp": 1, "read": {}}
    assert post(read).status_code == 200
    assert conv() is None


# --- POST: ingest --------------------------------------------------------------------------


def test_text_is_saved_with_decide_and_profile_jobs(published):
    assert post(wh.text("u1", "හලෝ", mid="m1")).status_code == 200

    [ev] = events()
    assert (ev.kind, ev.source_key, ev.text, ev.direction, ev.actionable, ev.revision) == (
        "text",
        "m1",
        "හලෝ",
        "in",
        True,
        1,
    )
    c = conv()
    assert (c.revision, c.ownership, c.pending_attachment) == (1, "bot", False)
    assert c.last_inbound_at == ev.meta_ts
    decide, profile = jobs()
    assert (decide.kind, decide.queue, decide.idempotency_key, decide.ref_id) == (
        "decide",
        "inbound",
        f"decide:{ev.id}",
        ev.id,
    )
    assert debounce_seconds(decide) == 1.5
    assert (profile.kind, profile.queue, profile.idempotency_key) == (
        "profile_fetch",
        "profile",
        f"profile:{c.id}",
    )
    # The decide job is published with the debounce delay, so a worker never gets it early
    # and drops it until the 10-second sweep (found by the S18 load test).
    assert published == [(decide.id, "inbound", 1.5), (profile.id, "profile", 0)]


def test_batch_with_duplicate_and_new_event():
    assert post(wh.text("u1", "one", mid="m1")).status_code == 200
    assert post(wh.text("u1", "one", mid="m1"), wh.text("u1", "two", mid="m2")).status_code == 200
    assert [e.source_key for e in events()] == ["m1", "m2"]
    assert conv().revision == 2
    assert [j.kind for j in jobs()] == ["decide", "profile_fetch", "decide"]


def test_profile_is_fetched_once_and_not_after_name_known():
    post(wh.text("u1", "a"))
    post(wh.text("u1", "b"))
    sql("UPDATE conversations SET first_name_at = now() WHERE psid = 'u1'")
    post(wh.text("u1", "c"))
    assert [j.kind for j in jobs()] == ["decide", "profile_fetch", "decide", "decide"]


def test_attachment_sets_pending_attachment():
    post(wh.attachment("u1", ("image",)))
    assert conv().pending_attachment is True
    assert events()[0].attachment_types == ["image"]


@pytest.mark.parametrize(
    "item",
    [
        wh.quick_reply("u1", "LANG:en"),
        wh.postback("u1", "MENU:HUMAN"),
        wh.postback("u1", "GET_STARTED", mid=False),
    ],
)
def test_buttons_are_actionable(item):
    post(item)
    assert conv().revision == 1
    assert jobs()[0].kind == "decide"


def test_late_event_is_saved_but_does_not_bump_the_revision():
    ts = wh.now_ms()
    post(wh.text("u1", "new", ts=ts))
    post(wh.text("u1", "old", ts=ts - 5000))
    new, old = events()
    assert (old.text, old.actionable, old.revision) == ("old", False, None)
    c = conv()
    assert (c.revision, c.last_inbound_at) == (1, new.meta_ts)
    assert [j.kind for j in jobs()].count("decide") == 1


def test_message_crossing_our_reply_is_not_late():
    ts = wh.now_ms()
    post(wh.text("u1", "first", ts=ts))
    post(wh.bot_echo("u1", "our reply", ts=ts + 2000))
    post(wh.text("u1", "sent before the reply arrived", ts=ts + 1800))
    crossed = events()[-1]
    assert (crossed.actionable, crossed.revision) == (True, 2)
    assert conv().revision == 2


def test_late_attachment_does_not_set_pending():
    ts = wh.now_ms()
    post(wh.text("u1", "new", ts=ts))
    post(wh.attachment("u1", ts=ts - 5000))
    assert conv().pending_attachment is False


def test_referral_arriving_after_the_first_message():
    ts = wh.now_ms()
    post(wh.text("u1", "hi", ts=ts))
    assert conv().first_referral is None
    post(wh.referral("u1", ref="ad-a", ad_id="111", ts=ts + 1000))
    post(wh.referral("u1", ref="ad-b", ad_id="222", ts=ts + 2000))
    c = conv()
    assert (c.first_referral["ref"], c.first_referral["ad_id"]) == ("ad-a", "111")
    assert (c.last_referral["ref"], c.last_referral["ad_id"]) == ("ad-b", "222")
    assert c.revision == 1  # a referral alone is not a turn
    post(wh.referral("u1", ref="ad-old", ts=ts - 1000))  # late: never becomes the last
    assert conv().last_referral["ref"] == "ad-b"


def test_referral_on_the_first_message():
    item = wh.postback("u1", "GET_STARTED")
    item["postback"]["referral"] = {"ref": "ad-a", "source": "ADS", "ad_id": "111"}
    post(item)
    c = conv()
    assert c.first_referral == c.last_referral
    assert c.first_referral["source"] == "ADS"


def test_staff_echo_opens_a_handoff_and_cancels_automation():
    post(wh.text("u1", "hi"))
    [decide] = [j for j in jobs() if j.kind == "decide"]
    post(wh.staff_echo("u1", "staff reply"))

    c = conv()
    assert (c.ownership, c.revision) == ("human", 1)
    [h] = sql("SELECT * FROM handoffs WHERE conversation_id = :c", c=c.id).all()
    assert (h.status, h.primary_reason) == ("open", "STAFF_TAKEOVER")
    assert sql("SELECT status FROM jobs WHERE id = :j", j=decide.id).scalar() == "cancelled"
    echo = events()[-1]
    assert (echo.kind, echo.direction, echo.actionable) == ("echo_staff", "out", False)


def test_bot_echo_is_stored_only():
    post(wh.bot_echo("u1", "our reply", metadata="5"))
    [ev] = events()
    assert (ev.kind, ev.echo_metadata, ev.actionable) == ("echo_bot", "5", False)
    c = conv()
    assert (c.ownership, c.revision) == ("bot", 0)
    assert jobs() == []


def test_message_while_human_owned_still_queues_decide():
    post(wh.staff_echo("u1", "staff"))
    post(wh.text("u1", "thanks"))
    assert conv().revision == 1
    assert any(j.kind == "decide" and j.status == "pending" for j in jobs())


# --- failures ------------------------------------------------------------------------------


def test_redis_down_still_returns_200_and_the_sweeper_publishes(monkeypatch):
    def broker_down(*args, **kwargs):
        raise BrokerError("connection refused")

    monkeypatch.setattr(tasks, "publish", REAL_PUBLISH)
    monkeypatch.setattr(tasks.run_job, "apply_async", broker_down)
    assert post(wh.text("u1", "hi")).status_code == 200
    decide = jobs()[0]
    assert (decide.kind, decide.status, decide.enqueued_at) == ("decide", "pending", None)

    swept = []
    monkeypatch.setattr(sweeper, "publish", lambda *args: swept.append(args) or True)
    sql("UPDATE jobs SET due_at = now() - interval '1 second' WHERE id = :j", j=decide.id)
    sweeper.sweep_jobs()
    assert (decide.id, "inbound") in swept


def test_database_down_returns_503(monkeypatch):
    dead = create_engine(
        "postgresql+psycopg://eta:test@127.0.0.1:1/eta", connect_args={"connect_timeout": 1}
    )

    @contextmanager
    def down():
        with Session(dead) as session, session.begin():
            yield session

    monkeypatch.setattr(ingest, "transaction", down)
    assert post(wh.text("u1", "a"), wh.text("u1", "b")).status_code == 503


def test_lock_timeout_is_reported_as_a_busy_conversation():
    # ingest_batch relies on this exact exception shape to retry instead of stopping.
    from psycopg.errors import LockNotAvailable
    from sqlalchemy.exc import OperationalError

    from app.jobs.locks import conversation_lock

    with transaction() as holder:
        assert conversation_lock(holder, 424242)
        with pytest.raises(OperationalError) as caught, transaction() as session:
            session.execute(text("SET LOCAL lock_timeout = '100ms'"))
            conversation_lock(session, 424242, wait=True)
    assert isinstance(caught.value.orig, LockNotAvailable)


def test_busy_conversation_returns_503_and_saves_nothing(monkeypatch):
    from app.jobs.locks import conversation_lock

    post(wh.text("u1", "first"))
    monkeypatch.setattr(ingest, "LOCK_TIMEOUT", "100ms")
    with transaction() as holder:
        assert conversation_lock(holder, conv().id)
        assert post(wh.text("u1", "second"), wh.text("u2", "other")).status_code == 503
    assert len(events()) == 1 and len(events("u2")) == 1


def test_one_failing_event_does_not_block_the_others(monkeypatch):
    real = ingest.ingest_event

    def flaky(session, ev):
        if ev.psid == "bad":
            raise RuntimeError("boom")
        return real(session, ev)

    monkeypatch.setattr(ingest, "ingest_event", flaky)
    batch = (wh.text("bad", "x", mid="mb"), wh.text("u1", "ok", mid="mo"))
    # A permanent failure is logged and skipped, so Meta does not retry forever.
    assert post(*batch).status_code == 200
    assert [e.text for e in events()] == ["ok"]
    assert events("bad") == []


# --- ingest_event directly -----------------------------------------------------------------


def test_ingest_event_returns_new_jobs_and_nothing_for_duplicates():
    [ev] = to_events(wh.event(wh.text("u1", "hi", mid="m9")), PAGE, wh.TEST_APP_ID)
    with transaction() as session:
        first = ingest.ingest_event(session, ev)
    with transaction() as session:
        again = ingest.ingest_event(session, ev)
    assert [j.id for j in jobs()] == first and again == []


def test_debounce_comes_from_settings():
    sql("UPDATE settings SET value = '3000' WHERE key = 'debounce_ms'")
    try:
        post(wh.text("u1", "hi"))
    finally:
        sql("UPDATE settings SET value = '1500' WHERE key = 'debounce_ms'")
    assert debounce_seconds(jobs()[0]) == 3.0


def test_default_debounce_without_setting():
    sql("DELETE FROM settings WHERE key = 'debounce_ms'")
    try:
        post(wh.text("u1", "hi"))
    finally:
        sql("INSERT INTO settings (key, value) VALUES ('debounce_ms', '1500')")
    assert debounce_seconds(jobs()[0]) == 1.5
