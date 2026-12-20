"""The dashboard for a Facebook Page answered by browser (design §33, plan §4.4, §7.4)."""

from fastapi.testclient import TestClient

from app.fbweb import commands
from tests.integration.test_screens import post, screens, signed_in  # noqa: F401 (fixture)
from tests.support.flow import sql

FB_ID = "1078683011987726"
PAGE = "fbweb:" + FB_ID
TESTER = "2001"


def added() -> TestClient:
    c = signed_in()
    response = post(c, "/pages/browser", page_id=FB_ID, name="Web Shop")
    assert response.status_code == 200, response.text
    return c


def report(**extra):
    """The bridge reported in, logged in, with one recent chat."""
    commands.heartbeat(PAGE, {"session": "s1", "state": "ok",
                              "chats": [{"psid": TESTER, "name": "Tester", "at": 1766200000}],
                              **extra})  # fmt: skip


def test_add_a_browser_page():
    c = added()
    row = sql("SELECT * FROM pages WHERE id = :p", p=PAGE).one()
    assert (row.channel, row.fbweb_mode, row.name) == ("fbweb", "off", "Web Shop")
    blockers = "SELECT kind FROM automation_blockers WHERE page_id = :p AND resolved_at IS NULL"
    assert sql(blockers, p=PAGE).scalars().all() == ["NO_CAP"]
    view = c.get(f"/pages/{PAGE}").text
    assert "Start check" in view and "Browser status" in view and "Random waits" in view
    assert "Never reported" in view
    for meta_only in ("Replace the token", "Ice breakers", "Set up labels and menu"):
        assert meta_only not in view
    listing = c.get("/pages").text
    assert "Facebook (browser)" in listing and "Add a Facebook Page (browser)" in listing


def test_add_refuses_bad_ids_and_doubles():
    c = signed_in()
    assert post(c, "/pages/browser", page_id="abc", name="X").status_code == 400
    added()
    again = post(c, "/pages/browser", page_id=FB_ID, name="Again")
    assert again.status_code == 400 and "already added" in again.text


def test_reps_see_but_cannot_change():
    added()
    rep = signed_in("rep")
    view = rep.get(f"/pages/{PAGE}").text
    assert "Start check" in view and "Send test reply" not in view
    assert post(rep, f"/pages/{PAGE}/browser/mode", mode="test").status_code == 403


def test_the_start_check_from_test_to_live_and_back():
    c = added()
    assert post(c, f"/pages/{PAGE}/browser/mode", mode="test").status_code == 303
    report()
    view = c.get(f"/pages/{PAGE}").text
    assert "Tester" in view and "Working" in view
    assert post(c, f"/pages/{PAGE}/browser/test-chat", psid=TESTER).status_code == 303
    refused = post(c, f"/pages/{PAGE}/browser/mode", mode="live")
    assert refused.status_code == 400 and "test reply" in refused.text
    sent = post(c, f"/pages/{PAGE}/browser/test", text="Test please ignore")
    assert sent.status_code == 303  # a reload of the screen does not send it again
    assert sent.headers["location"] == f"/pages/{PAGE}?done=sent"
    assert "Test reply queued" in c.get(sent.headers["location"]).text
    assert "Sending" in c.get(f"/pages/{PAGE}").text
    command = commands.claim_next(PAGE)["command"]
    commands.save_result(PAGE, command["id"], {"outcome": "ok", "mid": "mid.$t"})
    assert "A test reply went out in this login" in c.get(f"/pages/{PAGE}").text
    assert post(c, f"/pages/{PAGE}/browser/mode", mode="live").status_code == 303
    assert "Live: answering every chat" in c.get(f"/pages/{PAGE}").text
    assert post(c, f"/pages/{PAGE}/browser/mode", mode="test").status_code == 303
    assert sql("SELECT fbweb_mode FROM pages WHERE id = :p", p=PAGE).scalar() == "test"


def test_a_failed_test_reply_shows_its_reason():
    c = added()
    post(c, f"/pages/{PAGE}/browser/mode", mode="test")
    report()
    post(c, f"/pages/{PAGE}/browser/test-chat", psid=TESTER)
    post(c, f"/pages/{PAGE}/browser/test", text="hi")
    command = commands.claim_next(PAGE)["command"]
    commands.save_result(PAGE, command["id"], {"outcome": "failed", "reason": "chat not found"})
    view = c.get(f"/pages/{PAGE}").text
    assert "Failed" in view and "chat not found" in view


def test_waits_save_and_reset():
    c = added()
    form = {f"{k}.{end}": str(v[0] if end == "from" else v[1])
            for k, v in commands.DEFAULT_DELAYS.items() for end in ("from", "to")}  # fmt: skip
    form["read.from"], form["read.to"] = "1", "3"
    assert post(c, f"/pages/{PAGE}/browser/delays", **form).status_code == 303
    stored = sql("SELECT fbweb_delays FROM pages WHERE id = :p", p=PAGE).scalar()
    assert stored["read"] == [1.0, 3.0]
    form["typing.to"] = "30"  # above the 8 s cap inside a reply
    assert post(c, f"/pages/{PAGE}/browser/delays", **form).status_code == 400
    form["typing.to"] = "x"
    assert post(c, f"/pages/{PAGE}/browser/delays", **form).status_code == 400
    assert post(c, f"/pages/{PAGE}/browser/delays", reset="1").status_code == 303
    assert sql("SELECT fbweb_delays FROM pages WHERE id = :p", p=PAGE).scalar() is None


def test_login_problem_is_shown():
    c = added()
    post(c, f"/pages/{PAGE}/browser/mode", mode="test")
    report(state="login_needed")
    view = c.get(f"/pages/{PAGE}").text
    assert "log in again in the Chrome window" in view and "Login needed" in view


def test_remove_a_browser_page_calls_no_meta():
    c = added()
    response = post(c, f"/pages/{PAGE}/remove", confirm=PAGE)
    assert response.status_code in (200, 303)
    assert sql("SELECT status FROM pages WHERE id = :p", p=PAGE).scalar() == "removed"


def test_a_browser_chat_tells_staff_where_to_answer():
    c = added()
    conv = sql(
        "INSERT INTO conversations (page_id, psid, ownership) VALUES (:p, :u, 'human') "
        "RETURNING id",
        p=PAGE, u=TESTER,
    ).scalar()  # fmt: skip
    sql("INSERT INTO handoffs (conversation_id, status, primary_reason, reasons) "
        "VALUES (:c, 'open', 'NO_MATCH', ARRAY['NO_MATCH'])", c=conv)  # fmt: skip
    view = c.get(f"/conversations/{conv}").text
    assert "Open this chat in Meta Business Suite" in view and "Refresh name" not in view
    assert "Facebook (browser)" in c.get("/queue").text
