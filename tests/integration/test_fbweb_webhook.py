"""The browser bridge's endpoints, queue, heartbeat, and modes against the real database
(design §33, plan §4.4, §5.1, §7.2)."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db.session import get_engine, transaction
from app.fbweb import client as fbweb_client
from app.fbweb import commands
from app.fbweb.commands import FbwebError
from app.jobs import tasks
from app.meta import errors
from app.webhook.main import app

client = TestClient(app)
FB_ID = "1078683011987726"
PAGE = "fbweb:" + FB_ID
BASE = f"/webhooks/fbweb/{FB_ID}"
SECRET = {"X-Fbweb-Secret": "test-fbweb-secret"}
TESTER, OTHER = "2001", "2002"


def sql(statement: str, **params):
    with get_engine().begin() as conn:
        return conn.execute(text(statement), params)


def clean_all():
    convs = "SELECT id FROM conversations WHERE page_id = :p"
    sql(
        "DELETE FROM audit_log WHERE target_type = 'handoff' AND target_id IN (SELECT h.id::text "
        "FROM handoffs h JOIN conversations c ON c.id = h.conversation_id WHERE c.page_id = :p)",
        p=PAGE,
    )
    for table in ("jobs", "handoffs", "events"):
        sql(f"DELETE FROM {table} WHERE conversation_id IN ({convs})", p=PAGE)  # noqa: S608
    sql("DELETE FROM fbweb_commands WHERE page_id = :p", p=PAGE)
    sql("DELETE FROM conversations WHERE page_id = :p", p=PAGE)
    sql(
        "DELETE FROM jobs WHERE kind = 'blocker_handoff' AND ref_id IN "
        "(SELECT id FROM automation_blockers WHERE page_id = :p)",
        p=PAGE,
    )
    sql("DELETE FROM automation_blockers WHERE page_id = :p", p=PAGE)
    sql("DELETE FROM heartbeats WHERE component = 'fbweb'")
    sql("DELETE FROM audit_log WHERE target_id = :p OR action LIKE 'fbweb_%'", p=PAGE)
    sql(
        "DELETE FROM audit_log WHERE actor_id IN "
        "(SELECT id FROM users WHERE email = 'admin@fbweb.test')"
    )
    sql("DELETE FROM budget_periods WHERE page_id = :p", p=PAGE)
    sql("DELETE FROM pages WHERE id = :p", p=PAGE)
    sql("DELETE FROM media_files WHERE sha256 = 'fbweb-test'")
    sql("DELETE FROM users WHERE email = 'admin@fbweb.test'")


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
def admin() -> int:
    return sql(
        "INSERT INTO users (email, name, role, password_hash) "
        "VALUES ('admin@fbweb.test', 'A', 'admin', 'x') RETURNING id"
    ).scalar()


@pytest.fixture
def page():
    sql(
        "INSERT INTO pages (id, name, channel, fbweb_mode, fbweb_test_psid) "
        "VALUES (:p, 'Web Shop', 'fbweb', 'test', :t)",
        p=PAGE, t=TESTER,
    )  # fmt: skip


def mode() -> str:
    return sql("SELECT fbweb_mode FROM pages WHERE id = :p", p=PAGE).scalar()


def set_mode_raw(value: str):
    sql("UPDATE pages SET fbweb_mode = :m WHERE id = :p", m=value, p=PAGE)


def beat(**report):
    report.setdefault("session", "s1")
    return client.post(BASE + "/heartbeat", json=report, headers=SECRET)


def chat(psid=TESTER, mid="mid.$1", text_="hello"):
    return {"psid": psid, "name": "Nimal Perera",
            "bubbles": [{"mid": mid, "dir": "in", "text": text_}]}  # fmt: skip


def add(kind="send_text", payload=None, **kw) -> int:
    with transaction() as session:
        return commands.add(session, PAGE, kind, payload or {"psid": TESTER, "text": "hi"}, **kw)


def command(command_id: int):
    return sql("SELECT * FROM fbweb_commands WHERE id = :i", i=command_id).one()


def events():
    return sql(
        "SELECT e.* FROM events e JOIN conversations c ON c.id = e.conversation_id "
        "WHERE c.page_id = :p ORDER BY e.id",
        p=PAGE,
    ).all()


def blockers():
    return [r.kind for r in sql(
        "SELECT kind FROM automation_blockers WHERE page_id = :p AND resolved_at IS NULL",
        p=PAGE,
    )]  # fmt: skip


def result(command_id: int, **body):
    return client.post(f"{BASE}/commands/{command_id}/result", json=body, headers=SECRET)


def claim():
    return client.post(BASE + "/commands/next", headers=SECRET).json()


# ---- Access ---------------------------------------------------------------------------


def test_secret_and_page_id_checked(page):
    assert client.post(BASE + "/heartbeat", json={}).status_code == 401
    wrong = {"X-Fbweb-Secret": "no"}
    assert client.post(BASE + "/heartbeat", json={}, headers=wrong).status_code == 401
    bad_id = client.post("/webhooks/fbweb/abc/heartbeat", json={}, headers=SECRET)
    assert bad_id.status_code == 404


def test_off_when_no_secret(page, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "fbweb_secret", None)
    assert client.post(BASE + "/heartbeat", json={}, headers=SECRET).status_code == 404


def test_heartbeat_for_unknown_page_is_404():
    assert beat().status_code == 404


# ---- Events -------------------------------------------------------------------------


def test_test_mode_saves_only_the_test_chat(page):
    assert client.post(BASE + "/events", json=chat(), headers=SECRET).json() == {"saved": True}
    other = client.post(BASE + "/events", json=chat(OTHER, "mid.$2"), headers=SECRET)
    assert other.json() == {"saved": False}
    rows = events()
    assert len(rows) == 1 and rows[0].source_key == "web:mid.$1"


def test_live_saves_every_chat_and_drops_duplicates(page):
    set_mode_raw("live")
    for _ in range(2):
        assert client.post(BASE + "/events", json=chat(OTHER), headers=SECRET).status_code == 200
    assert len(events()) == 1


def test_off_saves_nothing(page):
    set_mode_raw("off")
    assert client.post(BASE + "/events", json=chat(), headers=SECRET).json() == {"saved": False}
    assert events() == []


def test_bad_body_is_400(page):
    assert client.post(BASE + "/events", content=b"nope", headers=SECRET).status_code == 400


# ---- Queue --------------------------------------------------------------------------


def test_claim_oldest_first_and_result(page):
    first, second = add(), add()
    got = claim()
    assert got["mode"] == "test" and got["command"]["id"] == first
    assert command(first).status == "running" and command(first).attempts == 1
    assert result(first, outcome="ok", mid="mid.$x").status_code == 200
    row = command(first)
    assert row.status == "done" and row.result["mid"] == "mid.$x"
    assert result(first, outcome="ok").status_code == 409
    assert claim()["command"]["id"] == second


def test_late_command_is_cancelled_not_started(page):
    late = add()
    sql("UPDATE fbweb_commands SET deadline = now() - interval '1 second' WHERE id = :i", i=late)
    assert claim()["command"] is None
    row = command(late)
    assert row.status == "cancelled" and row.result["reason"] == commands.LATE


def test_off_hands_out_nothing(page):
    add()
    set_mode_raw("off")
    assert claim() == {"mode": "off", "command": None}


def test_mark_is_retried_then_given_up(page):
    mark = add("mark_handoff", {"psid": TESTER})
    for n in range(commands.MARK_ATTEMPTS):
        assert claim()["command"]["id"] == mark
        result(mark, outcome="failed")
        expected = "failed" if n == commands.MARK_ATTEMPTS - 1 else "waiting"
        assert command(mark).status == expected


def test_auth_result_blocks_and_goes_back_to_test(page, published):
    set_mode_raw("live")
    running, waiting = add(), add()
    claim()
    result(running, outcome="auth", reason="logged out")
    assert mode() == "test"
    assert blockers() == ["WEB_LOGIN"]
    assert command(running).status == "failed"
    assert command(waiting).status == "cancelled"
    assert command(waiting).result["reason"] == commands.RESET


def test_a_reset_keeps_handoff_marks(page):
    send, mark = add(), add("mark_handoff", {"psid": TESTER})
    with transaction() as session:
        commands.go_back_to_test(session, session.get(commands.Page, PAGE))
    assert command(send).status == "cancelled"
    assert command(mark).status == "waiting"  # staff still get the unread mark and label


def test_a_command_taken_with_no_result_is_given_up_or_retried(page):
    send, mark = add(), add("mark_handoff", {"psid": TESTER})
    claim(), claim()
    sql("UPDATE fbweb_commands SET claimed_at = now() - interval '3 minutes'")
    assert claim()["command"]["id"] == mark  # the mark is tried again
    assert command(send).status == "failed" and command(send).finished_at is not None


def test_a_logout_result_is_not_ready_until_the_bridge_reports_fine(page):
    beat(state="ok", logged_in=True)
    send = add()
    claim()
    result(send, outcome="auth", reason="logged out")
    with transaction() as session:
        assert not commands.bridge_ready(session, session.get(commands.Page, PAGE))
    beat(state="ok", logged_in=True)
    with transaction() as session:
        assert commands.bridge_ready(session, session.get(commands.Page, PAGE))


# ---- Media --------------------------------------------------------------------------


def test_media_only_for_a_running_send_file(page, admin):
    media_id = sql(
        "INSERT INTO media_files (sha256, kind, content_type, size_bytes, original_name, "
        "content, uploaded_by) VALUES ('fbweb-test', 'image', 'image/png', 3, 'a.png', "
        "'\\x010203', :u) RETURNING id",
        u=admin,
    ).scalar()
    file_cmd = add("send_file", {"psid": TESTER, "media_id": media_id})
    assert client.get(f"{BASE}/media/{file_cmd}", headers=SECRET).status_code == 404  # waiting
    claim()
    got = client.get(f"{BASE}/media/{file_cmd}", headers=SECRET)
    assert got.status_code == 200 and got.content == b"\x01\x02\x03"
    assert got.headers["content-type"] == "image/png"


# ---- Heartbeat and modes ------------------------------------------------------------


def test_heartbeat_saves_state_and_answers(page):
    body = beat(state="ok", chats=[{"psid": TESTER, "name": "N", "at": 1}, {"name": "x"}]).json()
    assert body["mode"] == "test" and body["test_psid"] == TESTER
    assert body["delays"] == commands.DEFAULT_DELAYS
    state = sql("SELECT fbweb_state FROM pages WHERE id = :p", p=PAGE).scalar()
    assert state["logged_in"] and [c["psid"] for c in state["chats"]] == [TESTER]
    beats = "SELECT count(*) FROM heartbeats WHERE component = 'fbweb' AND instance = :p"
    assert sql(beats, p=PAGE).scalar() == 1


def test_new_session_resets_to_test(page):
    beat(session="s1")
    sql("UPDATE pages SET fbweb_mode = 'live', fbweb_test_ok_at = now() WHERE id = :p", p=PAGE)
    waiting = add()
    beat(session="s1")
    assert mode() == "live"
    beat(session="s2")
    assert mode() == "test"
    assert sql("SELECT fbweb_test_ok_at FROM pages WHERE id = :p", p=PAGE).scalar() is None
    assert command(waiting).status == "cancelled"


def test_login_needed_opens_blocker(page):
    beat()
    set_mode_raw("live")
    beat(state="login_needed")
    assert mode() == "test" and blockers() == ["WEB_LOGIN"]
    beat(state="broken")
    assert sorted(blockers()) == ["WEB_BROKEN", "WEB_LOGIN"]


def test_start_needs_a_test_reply_in_this_session(page, admin):
    beat(session="s1", chats=[{"psid": TESTER, "name": "N"}])
    with transaction() as session, pytest.raises(FbwebError, match="test reply"):
        commands.set_mode(session, PAGE, "live", admin)
    with transaction() as session:
        test_id = commands.send_test(session, PAGE, " hello ", admin)
    assert command(test_id).payload == {"psid": TESTER, "text": "hello", "session": "s1"}
    claim()
    result(test_id, outcome="ok")
    with transaction() as session:
        commands.set_mode(session, PAGE, "live", admin)
    assert mode() == "live"
    with transaction() as session:
        commands.set_mode(session, PAGE, "test", admin)
    assert mode() == "test"


def test_test_reply_from_an_old_session_does_not_count(page, admin):
    beat(session="s1")
    with transaction() as session:
        test_id = commands.send_test(session, PAGE, "hello", admin)
    claim()
    beat(session="s2")  # the bridge restarted while the test reply was running
    result(test_id, outcome="ok")
    assert sql("SELECT fbweb_test_ok_at FROM pages WHERE id = :p", p=PAGE).scalar() is None


def test_start_needs_a_fresh_bridge(page, admin):
    sql(
        "UPDATE pages SET fbweb_test_ok_at = now(), fbweb_state = CAST(:s AS jsonb) "
        "WHERE id = :p",
        s='{"state": "ok", "at": "2026-01-01T00:00:00+00:00"}', p=PAGE,
    )  # fmt: skip
    with transaction() as session, pytest.raises(FbwebError, match="reported in"):
        commands.set_mode(session, PAGE, "live", admin)


def test_choose_test_chat_and_delays(page, admin):
    beat(chats=[{"psid": OTHER, "name": "N"}])
    with transaction() as session, pytest.raises(FbwebError):
        commands.choose_test_chat(session, PAGE, "9999", admin)
    with transaction() as session:
        commands.choose_test_chat(session, PAGE, OTHER, admin)
        commands.save_delays(session, PAGE, {"read": [1, 2]}, admin)
    assert sql("SELECT fbweb_test_psid FROM pages WHERE id = :p", p=PAGE).scalar() == OTHER
    assert beat().json()["delays"]["read"] == [1.0, 2.0]
    for bad in ({"nope": [1, 2]}, {"read": [3, 2]}, {"read": [-1, 2]}):
        with transaction() as session, pytest.raises(FbwebError):
            commands.save_delays(session, PAGE, bad, admin)


def test_send_test_needs_a_session_and_test_mode(page, admin):
    with transaction() as session, pytest.raises(FbwebError, match="reported in"):
        commands.send_test(session, PAGE, "hi", admin)  # no session yet
    beat()
    set_mode_raw("off")
    with transaction() as session, pytest.raises(FbwebError, match="Test"):
        commands.send_test(session, PAGE, "hi", admin)


def test_action_delays_are_capped(page, admin):
    with transaction() as session, pytest.raises(FbwebError, match="8 seconds"):
        commands.save_delays(session, PAGE, {"typing": [1, 9]}, admin)
    with transaction() as session:
        commands.save_delays(session, PAGE, {"break_for": [60, 600]}, admin)


# ---- Sending through the bridge (plan §5.1) ------------------------------------------


@pytest.fixture
def bridge(monkeypatch):
    """Plays the bridge once, at the sender's first look at the result."""
    steps = []

    def fake_sleep(_seconds):
        if steps:
            steps.pop(0)()

    monkeypatch.setattr(fbweb_client.time, "sleep", fake_sleep)
    return steps


def newest() -> int:
    return sql("SELECT max(id) FROM fbweb_commands WHERE page_id = :p", p=PAGE).scalar()


def answer(**body):
    def step():
        claim()
        result(newest(), **body)

    return step


def test_send_ok_returns_the_mid(page, bridge):
    bridge.append(answer(outcome="ok", mid="mid.$sent"))
    outcome, mid = fbweb_client.send_text(PAGE, None, TESTER, "Hi", None)
    assert (outcome.kind, mid) == (errors.OK, "mid.$sent")
    assert command(newest()).payload == {"psid": TESTER, "text": "Hi"}


def test_send_ok_without_mid_is_uncertain(page, bridge):
    bridge.append(answer(outcome="ok"))
    assert fbweb_client.send_text(PAGE, None, TESTER, "Hi", None)[0].kind == errors.UNCERTAIN


@pytest.mark.parametrize(("given", "kind"), [
    ("auth", errors.AUTH), ("permission", errors.PERMISSION),
    ("permanent", errors.PERMANENT), ("uncertain", errors.UNCERTAIN),
    ("something", errors.PERMANENT),
])  # fmt: skip
def test_send_failures_map(page, bridge, given, kind):
    bridge.append(answer(outcome=given))
    assert fbweb_client.send_text(PAGE, None, TESTER, "Hi", None)[0].kind == kind


def test_send_not_taken_in_time_is_retryable(page, bridge):
    bridge.append(lambda: sql(
        "UPDATE fbweb_commands SET deadline = now() - interval '1 second' WHERE id = :i",
        i=newest(),
    ))  # fmt: skip
    outcome, _ = fbweb_client.send_text(PAGE, None, TESTER, "Hi", None)
    assert (outcome.kind, outcome.reason) == (errors.RETRYABLE, "fbweb_late")
    assert command(newest()).status == "cancelled"


def test_send_taken_without_result_is_uncertain(page, bridge):
    def stuck():
        claim()
        sql("UPDATE fbweb_commands SET claimed_at = now() - interval '1 minute' WHERE id = :i",
            i=newest())  # fmt: skip

    bridge.append(stuck)
    outcome, _ = fbweb_client.send_text(PAGE, None, TESTER, "Hi", None)
    assert (outcome.kind, outcome.reason) == (errors.UNCERTAIN, "fbweb_no_result")


def test_send_dropped_by_a_reset_hands_off(page, bridge):
    bridge.append(lambda: beat(session="new"))
    outcome, _ = fbweb_client.send_text(PAGE, None, TESTER, "Hi", None)
    assert (outcome.kind, outcome.reason) == (errors.PERMANENT, "fbweb_reset")


def test_send_refused_outside_the_mode(page, bridge):
    outcome, _ = fbweb_client.send_text(PAGE, None, OTHER, "Hi", None)  # test mode, not tester
    assert (outcome.kind, outcome.reason) == (errors.PERMANENT, "fbweb_not_allowed")
    assert newest() is None


def test_buttons_become_a_numbered_list(page, bridge):
    buttons = [{"title": "Download link", "payload": "BTN:a"},
               {"title": "How to register", "payload": "BTN:b"}]  # fmt: skip
    bridge.append(answer(outcome="ok", mid="mid.$1"))
    fbweb_client.send_text(PAGE, None, TESTER, "Hello", buttons)
    assert command(newest()).payload["text"] == "Hello\n\n1. Download link\n2. How to register"
    bridge.append(answer(outcome="ok", mid="mid.$2"))
    fbweb_client.send_file(PAGE, None, TESTER, 7, "image", buttons)
    payload = command(newest()).payload
    assert payload["media_id"] == 7 and payload["after_text"].startswith("1. Download link")


# ---- Staff signal, alert, resume, clean-up (plan §6, §7.3) ----------------------------


def conversation(psid=TESTER) -> int:
    return sql(
        "INSERT INTO conversations (page_id, psid) VALUES (:p, :u) RETURNING id", p=PAGE, u=psid
    ).scalar()


def kinds() -> list[str]:
    return [r.kind for r in sql(
        "SELECT kind FROM fbweb_commands WHERE page_id = :p ORDER BY id", p=PAGE
    )]  # fmt: skip


def handoff(conv_id: int, reason: str) -> int:
    from app.db.models.conversations import Conversation
    from app.handoff.handoff import open_handoff
    from app.jobs.locks import conversation_lock

    with transaction() as session:
        conversation_lock(session, conv_id, wait=True)
        return open_handoff(session, session.get(Conversation, conv_id), reason)


def test_handoff_marks_the_chat_and_return_removes_the_label(page, admin):
    from app.handoff.handoff import resolve_handoff

    conv_id = conversation()
    handoff_id = handoff(conv_id, "NO_MATCH")
    handoff(conv_id, "SENSITIVE_TOPIC")  # a second reason: no second mark
    assert kinds() == ["mark_handoff"]
    row = sql("SELECT * FROM fbweb_commands WHERE page_id = :p", p=PAGE).one()
    assert row.payload == {"psid": TESTER} and row.conversation_id == conv_id
    with transaction() as session:
        assert resolve_handoff(session, handoff_id, admin, return_to_bot=True)
    assert kinds() == ["mark_handoff", "label_remove"]


def test_staff_takeover_is_not_marked(page):
    handoff(conversation(), "STAFF_TAKEOVER")
    assert kinds() == []


def test_browser_down_alert(page):
    from app.alerts.health import fbweb_down

    def check():
        with transaction() as session:
            return fbweb_down(session, session.scalar(text("SELECT now()")))

    assert check() == "The Facebook browser stopped reporting for Web Shop."
    beat()
    assert check() is None
    sql("UPDATE heartbeats SET at = now() - interval '3 minutes' WHERE component = 'fbweb'")
    assert check() is not None
    set_mode_raw("off")
    assert check() is None  # off on purpose: no alert


def test_resume_needs_a_working_bridge(page, admin):
    from app.budget.blockers import CannotResolve, open_blocker, resolve_blocker

    with transaction() as session:
        open_blocker(session, "WEB_LOGIN", "test", page_id=PAGE)
    with transaction() as session, pytest.raises(CannotResolve):
        resolve_blocker(session, "WEB_LOGIN", admin, page_id=PAGE)
    beat(state="ok")
    with transaction() as session:
        assert resolve_blocker(session, "WEB_LOGIN", admin, page_id=PAGE)


def test_purge_drops_old_commands_finished_or_not(page):
    from app.ops.purge import purge

    old, recent, waiting = add(), add(), add()
    stuck = add()
    sql("UPDATE fbweb_commands SET status = 'done', finished_at = now() - interval '8 days', "
        "created_at = now() - interval '8 days' WHERE id = :i", i=old)  # fmt: skip
    sql("UPDATE fbweb_commands SET status = 'running', created_at = now() - interval '8 days' "
        "WHERE id = :i", i=stuck)  # never finished  # fmt: skip
    sql("UPDATE fbweb_commands SET status = 'done', finished_at = now() WHERE id = :i", i=recent)
    with transaction() as session:
        assert purge(session)["fbweb_commands"] == 2
    left = {r.id for r in sql("SELECT id FROM fbweb_commands WHERE page_id = :p", p=PAGE)}
    assert left == {recent, waiting}
