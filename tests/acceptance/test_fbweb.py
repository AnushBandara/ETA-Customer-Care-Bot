"""T24 Messenger by browser against the running stack (requirements §11, plan §9).

A fake bridge stands in for Chrome: it posts chats to the webhook container with the secret,
reports in, and takes the workers' commands from the queue, as app/fbweb/bridge.py does.
The bridge itself is tested against a fake inbox page in tests/integration/test_fbweb_bridge.py,
and a reply not started by its deadline in tests/integration/test_fbweb_webhook.py.
"""

import itertools
import threading
import time

import httpx
import pytest

from app.db.session import transaction
from app.fbweb import commands
from app.handoff.handoff import resolve_handoff
from tests.acceptance.conftest import SPECS, settle, texts, wait
from tests.acceptance.conftest import post as meta_post
from tests.support import flow
from tests.support import webhook as wh
from tests.support.flow import sql

FB_ID = "1078683011987726"
PAGE = "fbweb:" + FB_ID
BASE = f"http://127.0.0.1:55001/webhooks/fbweb/{FB_ID}"
SECRET = {"X-Fbweb-Secret": "test-fbweb-secret"}
TESTER, OTHER = "4001", "4002"
MID = itertools.count(1)


class FakeBridge(threading.Thread):
    """Reports in every second and answers each command "ok" with a new message id, or not
    at all when `silent` (a send started with no result)."""

    def __init__(self):
        super().__init__(daemon=True)
        self.done: list[dict] = []
        self.logged_in, self.silent = True, False
        self.stopped = threading.Event()

    def beat(self) -> None:
        report = {"session": "s1", "logged_in": self.logged_in,
                  "state": "ok" if self.logged_in else "login_needed",
                  "chats": [{"psid": TESTER, "name": "Nimal Perera", "at": 1}]}  # fmt: skip
        httpx.post(BASE + "/heartbeat", json=report, headers=SECRET, timeout=5)

    def run(self) -> None:
        last = 0.0
        while not self.stopped.is_set():
            if time.monotonic() - last >= 1:
                self.beat()
                last = time.monotonic()
            command = httpx.post(BASE + "/commands/next", headers=SECRET, timeout=5).json()
            command = command["command"]
            if command is None:
                time.sleep(0.2)
                continue
            self.done.append(command)
            if not self.silent:
                body = {"outcome": "ok", "mid": f"mid.$bot{next(MID)}"}
                httpx.post(f"{BASE}/commands/{command['id']}/result", json=body,
                           headers=SECRET, timeout=5)  # fmt: skip

    def kinds(self, psid: str) -> list[str]:
        return [c["kind"] for c in self.done if c["payload"].get("psid") == psid]

    def texts(self, psid: str) -> list[str]:
        return [c["payload"]["text"] for c in self.done
                if c["payload"].get("psid") == psid and "text" in c["payload"]]  # fmt: skip


def say(psid: str, bubble: dict) -> dict:
    chat = {"psid": psid, "name": "Nimal Perera", "bubbles": [bubble]}
    saved = httpx.post(BASE + "/events", json=chat, headers=SECRET, timeout=10).json()
    settle()
    return saved


def text(value: str, direction: str = "in") -> dict:
    return {"mid": f"mid.$c{next(MID)}", "dir": direction, "text": value, "from_bot": False}


def image() -> dict:
    return {"mid": f"mid.$c{next(MID)}", "dir": "in", "text": "", "attach": ["image"]}


def mode() -> str:
    return sql("SELECT fbweb_mode FROM pages WHERE id = :p", p=PAGE).scalar()


def blockers() -> list[str]:
    rows = sql("SELECT kind FROM automation_blockers WHERE page_id = :p AND resolved_at IS NULL",
               p=PAGE)  # fmt: skip
    return [r.kind for r in rows]


@pytest.fixture
def bridge():
    """An admin adds the browser Page and sets its cap; the bridge starts and reports in."""
    with transaction() as session:
        commands.add_browser_page(session, FB_ID, "Web Shop", flow.flow_user())
    sql("UPDATE budget_periods SET cap_micro = :c WHERE page_id = :p", c=flow.FLOW_CAP, p=PAGE)
    sql("UPDATE automation_blockers SET resolved_at = now() WHERE page_id = :p "
        "AND resolved_at IS NULL", p=PAGE)  # fmt: skip
    flow.make_catalog({k: v for k, v in SPECS.items() if k != "T_MODEL"}, page_id=PAGE)
    fake = FakeBridge()
    fake.start()
    wait(lambda: sql("SELECT fbweb_session FROM pages WHERE id = :p", p=PAGE).scalar(),
         what="the bridge to report in")  # fmt: skip
    yield fake
    fake.stopped.set()
    fake.join(5)


def start(fake: FakeBridge) -> None:
    """The start check: Test, the test chat, a sent test reply, then Start."""
    user = flow.flow_user()
    with transaction() as session:
        commands.set_mode(session, PAGE, "test", user)
        commands.choose_test_chat(session, PAGE, TESTER, user)
        commands.send_test(session, PAGE, "Test please ignore", user)
    wait(lambda: sql("SELECT fbweb_test_ok_at FROM pages WHERE id = :p", p=PAGE).scalar(),
         what="the test reply to be sent")  # fmt: skip
    with transaction() as session:
        commands.set_mode(session, PAGE, "live", user)


def test_t24_nothing_is_answered_before_start_then_the_start_check(bridge):
    assert say(TESTER, text("send the link please")) == {"saved": False}  # off after a login
    assert bridge.done == []
    with transaction() as session, pytest.raises(commands.FbwebError):
        commands.set_mode(session, PAGE, "live", flow.flow_user())  # no test reply yet
    start(bridge)
    assert bridge.texts(TESTER) == ["Test please ignore"] and mode() == "live"


def test_t24_greeting_with_the_name_and_the_list_then_a_number_and_button_words(bridge):
    start(bridge)
    say(OTHER, text("send the link please"))
    (greeting,) = bridge.texts(OTHER)
    assert greeting.startswith("Hi Nimal, here") and "1. More" in greeting
    say(OTHER, text("1"))
    say(OTHER, text("send the link please"))
    say(OTHER, text("more"))  # the button's words
    assert bridge.texts(OTHER)[1:] == ["Here it is", greeting, "Here it is"]


@pytest.mark.parametrize("bubble", [image(), text("can I talk to a person")],
                         ids=["image", "person"])  # fmt: skip
def test_t24_an_image_or_a_person_request_hands_off_silently(bridge, bubble):
    start(bridge)
    say(OTHER, bubble)
    assert flow.open_handoff_reasons(OTHER, PAGE)
    wait(lambda: "mark_handoff" in bridge.kinds(OTHER), what="the unread mark and the label")
    assert bridge.texts(OTHER) == []  # no reply


def test_t24_staff_take_over_and_return_to_bot_removes_the_label(bridge):
    start(bridge)
    say(OTHER, text("send the link please"))
    say(OTHER, text("I will help you", direction="out"))  # a person typed in Business Suite
    assert "STAFF_TAKEOVER" in flow.open_handoff_reasons(OTHER, PAGE)
    handoff = sql("SELECT h.id FROM handoffs h JOIN conversations c ON c.id = h.conversation_id "
                  "WHERE c.page_id = :p AND c.psid = :u AND h.status = 'open'",
                  p=PAGE, u=OTHER).scalar()  # fmt: skip
    with transaction() as session:
        resolve_handoff(session, handoff, flow.flow_user(), return_to_bot=True)
    wait(lambda: "label_remove" in bridge.kinds(OTHER), what="the label to be removed")
    say(OTHER, text("plain please"))
    assert bridge.texts(OTHER)[-1] == "Here it is"


def test_t24_a_lost_login_pauses_only_this_page(bridge):
    start(bridge)
    bridge.logged_in = False
    wait(lambda: blockers() == ["WEB_LOGIN"], what="the Page to pause")
    assert mode() == "test"
    say(TESTER, text("plain please"))
    assert bridge.texts(TESTER) == ["Test please ignore"]  # paused: no reply
    assert meta_post(wh.text("acc-t24-fb", "plain please")).status_code == 200
    settle()
    assert texts("acc-t24-fb") == ["Here it is"]  # the API Page still answers


def test_t24_a_send_started_with_no_result_goes_to_staff_and_is_never_resent(bridge):
    start(bridge)
    bridge.silent = True
    say(OTHER, text("plain please"))
    status = (
        "SELECT o.status FROM outbound_messages o JOIN conversations c "
        "ON c.id = o.conversation_id WHERE c.page_id = :p AND c.psid = :u"
    )
    wait(lambda: sql(status, p=PAGE, u=OTHER).scalar() == "uncertain", timeout=60,
         what="the send to be unsure")  # fmt: skip
    sql(
        "UPDATE outbound_messages SET dispatched_at = now() - interval '1 hour' "
        "WHERE status = 'uncertain'"
    )  # past the 2 minutes an echo may still come in
    wait(lambda: "SEND_UNCERTAIN" in flow.open_handoff_reasons(OTHER, PAGE), timeout=60,
         what="the sweeper to hand it to staff")  # fmt: skip
    assert bridge.texts(OTHER) == ["Here it is"]  # started once, never sent again
