"""The bridge in a hidden Chrome against a fake Business Suite inbox
(tests/support/fbweb_inbox.html; plan §4, §5.2, §6, S30.8)."""

import functools
import http.server
import threading
import time
from pathlib import Path

import httpx
import pytest

from app.fbweb.bridge import SCREEN_STRIKES, SENDS_PER_MINUTE, Bridge, Delays
from app.fbweb.inbox import Inbox, Late, LoginNeeded, ScreenChanged, Unsure
from app.fbweb.memory import Memory

sync_api = pytest.importorskip("playwright.sync_api")
SUPPORT = Path(__file__).parents[1] / "support"
TESTER, OTHER = "2001", "2002"


@pytest.fixture(scope="module")
def server():
    handler = functools.partial(
        type("Quiet", (http.server.SimpleHTTPRequestHandler,), {"log_message": lambda *a: None}),
        directory=str(SUPPORT),
    )
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/fbweb_inbox.html?asset_id=1&mailbox_id=1"
    httpd.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as playwright:
        try:
            chrome = playwright.chromium.launch(channel="chrome", headless=True)
        except sync_api.Error:
            pytest.skip("Google Chrome is not installed")
        yield chrome
        chrome.close()


@pytest.fixture
def page(browser, server):
    page = browser.new_page()
    page.goto(server)
    page.evaluate("""() => {
        fake.chat('2001', 'Nimal Perera', [
            {mid: 'mid.$old1', dir: 'in', text: 'old question'},
            {mid: 'mid.$old2', dir: 'out', text: 'old answer'},
        ]);
        fake.chat('2002', 'Kamala Silva');
    }""")
    yield page
    page.close()


@pytest.fixture
def inbox(page, server):
    return Inbox(page, server)


class FakeBot:
    """The bot's side of the bridge endpoints, in memory."""

    def __init__(self, mode="test", test_psid=TESTER):
        self.mode, self.test_psid = mode, test_psid
        self.beats, self.chats, self.results, self.commands = [], [], [], []
        self.files = {}

    def heartbeat(self, report):
        self.beats.append(report)
        return {"mode": self.mode, "test_psid": self.test_psid, "delays": {}}

    def events(self, chat):
        self.chats.append(chat)
        return True

    def next(self):
        return {"mode": self.mode, "command": self.commands.pop(0) if self.commands else None}

    def result(self, command_id, body):
        self.results.append((command_id, body))

    def media(self, command_id):
        return "image/png", self.files[command_id]


@pytest.fixture
def bot():
    return FakeBot()


@pytest.fixture
def bridge(bot, inbox, tmp_path):
    zero = {k: [0.0, 0.0] for k in ("click", "open_chat", "read", "typing", "bubble", "inbox")}
    delays = Delays(ranges={**zero, "break_every": [9e9, 9e9], "break_for": [0, 0]})
    inbox.pause = delays
    return Bridge(bot, inbox, Memory(tmp_path / "memory.db"), delays)


def fake(page, script):
    return page.evaluate(f"() => fake.{script}")


# ---- Inbox: what it reads and does ---------------------------------------------------


def test_rows_and_bubbles(inbox, page):
    rows = inbox.rows()
    assert [(r["psid"], r["name"], r["unread"]) for r in rows] == [
        (TESTER, "Nimal Perera", False), (OTHER, "Kamala Silva", False),
    ]  # fmt: skip
    fake(page, "incoming('2001', 'two\\nlines 🙂 සිංහල')")
    fake(page, "incoming('2001', '', ['image'])")
    fake(page, "incoming('2001', '', ['sticker'])")
    fake(page, "incoming('2001', '', ['audio'])")
    inbox.open_chat(TESTER)
    assert inbox.current() == TESTER
    bubbles = inbox.bubbles()
    assert [b["dir"] for b in bubbles] == ["in", "out", "in", "in", "in", "in"]
    assert bubbles[2]["text"] == "two\nlines 🙂 සිංහල"
    assert [b["attach"] for b in bubbles[3:]] == [["image"], ["image"], ["audio"]]
    assert inbox.rows()[0]["unread"]


def test_send_text_exactly(inbox, page):
    text = "Hello 🙂\nසිංහල​පණිවිඩය\nhttps://example.test"
    mid = inbox.send_text(TESTER, text)
    assert mid.startswith("mid.$out")
    last = fake(page, "get('2001')")["bubbles"][-1]
    assert (last["mid"], last["dir"], last["text"]) == (mid, "out", text)


def test_send_file_then_the_list(inbox, page, tmp_path):
    picture = tmp_path / "a.png"
    picture.write_bytes(b"\x89PNG")
    mid, list_mid = inbox.send_file(TESTER, str(picture), "1. Yes")
    bubbles = fake(page, "get('2001')")["bubbles"]
    assert bubbles[-2]["mid"] == mid and bubbles[-2]["attach"] == ["image"]
    assert (bubbles[-1]["mid"], bubbles[-1]["text"]) == (list_mid, "1. Yes")


def test_nothing_is_typed_after_the_command_time(inbox, page, tmp_path):
    inbox.deadline = time.monotonic() - 1
    count = len(fake(page, "get('2001')")["bubbles"])
    with pytest.raises(Late):
        inbox.send_text(TESTER, "too late")
    with pytest.raises(Late):
        inbox.send_file(TESTER, str(tmp_path / "x.png"))
    assert len(fake(page, "get('2001')")["bubbles"]) == count


def test_no_real_id_is_unsure(inbox, page, monkeypatch):
    monkeypatch.setattr("app.fbweb.inbox.NEW_BUBBLE", 1.0)
    fake(page, "set('noMid', true)")
    with pytest.raises(Unsure):
        inbox.send_text(TESTER, "hi")


def test_read_unread_and_label(inbox, page):
    fake(page, "incoming('2001', 'help')")
    inbox.open_chat(TESTER)
    inbox.mark_read()
    assert not fake(page, "get('2001')")["unread"]
    inbox.mark_handoff(TESTER)
    chat = fake(page, "get('2001')")
    assert chat["unread"] and chat["label"]
    inbox.mark_handoff(TESTER)  # again: nothing changes, nothing breaks
    inbox.label_remove(TESTER)
    assert not fake(page, "get('2001')")["label"]
    inbox.label_remove(TESTER)  # no label: nothing to do


def test_label_box_that_loads_late(inbox, page):
    fake(page, "set('labelBox', false)")
    page.evaluate("setTimeout(() => window.fake.set('labelBox', true), 700)")
    inbox.mark_handoff(TESTER)  # waits for the right panel instead of giving up at once
    assert fake(page, "get('2001')")["label"]


def test_missing_parts_and_logout(inbox, page, monkeypatch):
    monkeypatch.setattr("app.fbweb.inbox.WAIT_MS", 300)
    fake(page, "set('composer', false)")
    with pytest.raises(ScreenChanged):
        inbox.send_text(TESTER, "hi")
    fake(page, "set('labelBox', false)")
    with pytest.raises(ScreenChanged):
        inbox.mark_handoff(TESTER)
    fake(page, "set('loggedIn', false)")
    assert not inbox.logged_in()
    with pytest.raises(LoginNeeded):
        inbox.send_text(TESTER, "hi")


# ---- Bridge: the loop ----------------------------------------------------------------


def test_new_session_heartbeat_and_test_mode(bridge, bot, page):
    bridge.step()
    assert bot.beats[0]["session"] == bridge.session and bridge.mode == "test"
    assert bot.chats == []  # the baseline: nothing changed yet
    assert {c["psid"] for c in bridge.chats} == {TESTER, OTHER}
    fake(page, "incoming('2002', 'not the test chat')")
    fake(page, "incoming('2001', 'hello')")
    bridge.step()
    assert len(bot.chats) == 1
    chat = bot.chats[0]
    assert chat["psid"] == TESTER and chat["name"] == "Nimal Perera"
    assert [b["text"] for b in chat["bubbles"]] == ["hello"]  # older history is not new
    bridge.step()
    assert len(bot.chats) == 1  # unchanged rows are not opened again


def test_live_reads_every_changed_chat(bridge, bot, page):
    bot.mode = "live"
    bridge.step()
    fake(page, "incoming('2002', 'hi')")
    bridge.step()
    assert [c["psid"] for c in bot.chats] == [OTHER]


def test_a_caption_after_its_photo_is_read(bridge, bot, page):
    bot.mode = "live"
    bridge.step()
    fake(page, "incoming('2002', '', ['image'])")
    fake(page, "now('2002')")  # the photo just came: the chat is read again next turn
    bridge.step()
    fake(page, "caption('2002', 'with a caption')")  # same row time as the photo
    bridge.step()
    texts = [b["text"] for c in bot.chats for b in c["bubbles"]]
    assert texts.count("with a caption") == 1


def test_old_messages_are_not_new_after_a_first_send(bridge, bot, page):
    fake(page, "incoming('2001', 'old, before the test')")
    bridge.memory.set_utime(TESTER, 0)
    bot.commands.append({"id": 1, "kind": "send_test", "payload": {"psid": TESTER, "text": "Test"}})
    bridge.step()  # the test reply, to a chat the bridge never read
    bridge.step()  # the reply changed the row: the chat is read
    fake(page, "incoming('2001', 'hi')")
    bridge.step()
    texts = [b["text"] for c in bot.chats for b in c["bubbles"] if b["dir"] == "in"]
    assert texts == ["hi"]


def test_no_command_is_taken_while_20_sends_are_recent(bridge, bot):
    bridge.step()
    bridge.sent_at.extend([time.monotonic()] * SENDS_PER_MINUTE)
    bot.commands.append({"id": 1, "kind": "send_text", "payload": {"psid": TESTER, "text": "x"}})
    bridge.step()
    assert bot.results == [] and bot.commands  # still waiting in the queue, not taken


def test_a_very_long_message_is_cut_and_a_refused_chat_blocks_no_other(bridge, bot, page):
    bot.mode = "live"
    bridge.step()
    fake(page, "incoming('2001', 'x'.repeat(6000))")
    fake(page, "incoming('2002', 'hi')")
    refused = []
    real = bot.events

    def events(chat):
        if chat["psid"] == TESTER and not refused:
            refused.append(1)
            request = httpx.Request("POST", "http://bot.test")
            raise httpx.HTTPStatusError(
                "400", request=request, response=httpx.Response(400, request=request)
            )
        return real(chat)

    bot.events = events
    bridge.step()  # the first chat is refused once; the second is still read
    assert [c["psid"] for c in bot.chats] == [OTHER]
    bridge.step()  # read again next turn, cut to what the bot takes
    long = [b for c in bot.chats for b in c["bubbles"] if c["psid"] == TESTER]
    assert len(long[-1]["text"]) == 5000


def test_off_reads_nothing(bridge, bot, page):
    bot.mode = "off"
    bridge.step()
    fake(page, "incoming('2001', 'hello')")
    bridge.step()
    assert bot.chats == []


def test_send_command_and_own_echo(bridge, bot, page):
    bridge.step()
    bot.commands.append({"id": 1, "kind": "send_text", "payload": {"psid": TESTER, "text": "Hi"}})
    fake(page, "incoming('2001', 'hello')")
    bridge.step()  # the command first
    ((command_id, result),) = bot.results
    assert command_id == 1 and result["outcome"] == "ok" and result["mid"].startswith("mid.")
    assert not fake(page, "get('2001')")["unread"]  # marked read after the reply
    fake(page, "staff('2001', 'staff typed this')")
    bridge.step()
    bubbles = bot.chats[-1]["bubbles"]
    flags = {b["text"]: b["from_bot"] for b in bubbles}
    assert flags["Hi"] is True and flags["staff typed this"] is False


def test_file_command(bridge, bot, page):
    bridge.step()
    bot.files[2] = b"\x89PNG"
    payload = {"psid": TESTER, "media_id": 9, "after_text": "1. Yes"}
    bot.commands.append({"id": 2, "kind": "send_file", "payload": payload})
    bridge.step()
    assert bot.results[0][1]["outcome"] == "ok"
    assert fake(page, "get('2001')")["bubbles"][-1]["text"] == "1. Yes"


def test_handoff_commands(bridge, bot, page):
    bridge.step()
    bot.commands += [
        {"id": 3, "kind": "mark_handoff", "payload": {"psid": TESTER}},
        {"id": 4, "kind": "label_remove", "payload": {"psid": TESTER}},
        {"id": 5, "kind": "nonsense", "payload": {"psid": TESTER}},
    ]
    bridge.step()
    assert fake(page, "get('2001')")["label"]
    bridge.step()
    bridge.step()
    assert [r["outcome"] for _, r in bot.results] == ["ok", "ok", "failed"]
    assert not fake(page, "get('2001')")["label"]


def test_retries_of_one_command_count_once(bridge, bot, page, monkeypatch):
    monkeypatch.setattr("app.fbweb.inbox.WAIT_MS", 200)
    bridge.step()
    fake(page, "set('labelBox', false)")
    for _ in range(SCREEN_STRIKES):  # the bot tries the same handoff mark 3 times
        bot.commands.append({"id": 9, "kind": "mark_handoff", "payload": {"psid": TESTER}})
        bridge.step()
    assert [r["outcome"] for _, r in bot.results] == ["failed"] * 3
    assert bridge.state != "broken" and bridge.strikes == 1


def test_screen_changes_become_broken(bridge, bot, page):
    bridge.step()
    fake(page, "set('composer', false)")
    for n in range(SCREEN_STRIKES):
        payload = {"psid": TESTER, "text": "x"}
        bot.commands.append({"id": n, "kind": "send_text", "payload": payload})
        bridge.step()
    assert [r["outcome"] for _, r in bot.results] == ["failed", "failed", "permission"]
    assert bridge.state == "broken"
    bridge.last_beat = float("-inf")
    bridge.step()
    assert bot.beats[-1]["state"] == "broken"


def test_logout_is_reported(bridge, bot, page):
    bridge.step()
    fake(page, "set('loggedIn', false)")
    bot.commands.append({"id": 7, "kind": "send_text", "payload": {"psid": TESTER, "text": "x"}})
    bridge.step()
    assert bot.results[0][1]["outcome"] == "auth"
    bridge.step()  # the inbox read sees it too
    assert bridge.state == "login_needed"


def test_chat_not_listed_logout_url_and_waits(inbox, page, server, monkeypatch):
    with pytest.raises(ScreenChanged):
        inbox.open_chat("999")  # not among the rows: never opened by its address (stays empty)
    monkeypatch.setattr("app.fbweb.inbox.WAIT_MS", 200)
    with pytest.raises(ScreenChanged):
        inbox.open()  # the reloaded fake inbox has no chats: no chat list shows
    page.goto(server + "&next=/login")
    assert not inbox.logged_in()


def test_attach_button_missing(inbox, page, tmp_path):
    fake(page, "set('composer', false)")
    with pytest.raises(ScreenChanged):
        inbox.send_file(TESTER, str(tmp_path / "x.png"))


def test_second_message_in_a_known_chat(bridge, bot, page):
    bridge.step()
    fake(page, "incoming('2001', 'one')")
    bridge.step()
    fake(page, "incoming('2001', 'two')")
    bridge.step()
    assert [[b["text"] for b in c["bubbles"]] for c in bot.chats] == [["one"], ["two"]]


def test_screen_change_while_reading(bridge, bot, page):
    bridge.step()
    fake(page, "incoming('2001', 'hello')")
    page.evaluate("() => document.getElementById('region').remove()")
    bridge.step()
    assert bridge.strikes == 1 and bridge.error == "not found: message list"


def test_unexpected_error_in_a_send_is_uncertain(bridge, bot, page):
    bridge.step()
    bot.commands.append({"id": 8, "kind": "send_file", "payload": {"psid": TESTER, "media_id": 1}})
    bridge.step()  # bot.files has no file 8: the download fails
    assert bot.results[0][1] == {"outcome": "uncertain", "reason": "KeyError"}


def test_break_keeps_the_heartbeat(bridge, bot, page):
    bridge.step()
    bridge.delays.ranges["break_for"] = [0.05, 0.05]
    bridge.next_break = 0.0
    beats = len(bot.beats)
    assert bridge.step() == 0.0
    assert len(bot.beats) > beats and bridge.next_break > 1e9
