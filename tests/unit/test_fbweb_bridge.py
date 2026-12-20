"""The bridge's parts that need no browser: memory, delays, settings, bot calls (plan §4)."""

import time

import httpx
import pytest
import respx

from app.fbweb.bridge import BotApi, Config, Delays, newest
from app.fbweb.memory import OWN_WINDOW, Memory

URL = "http://bot.test/webhooks/fbweb/123"


def test_memory_remembers_chats_ids_and_own_texts(tmp_path):
    memory = Memory(tmp_path / "m.db")
    assert memory.utime("1") is None and not memory.knows_chat("1")
    memory.set_utime("1", 10)
    memory.set_utime("1", 11)
    memory.mark_seen("1", ["mid.$a", "mid.$a", "mid.$b"])
    assert memory.utime("1") == 11 and memory.seen("1") == {"mid.$a", "mid.$b"}
    memory.add_sent("1", None, "hello")
    memory.add_sent("1", "mid.$f", "")
    assert memory.is_own("1", "mid.$x", "hello")
    assert memory.is_own("1", "mid.$f", "")  # a file, by its id
    assert not memory.is_own("1", "mid.$y", "")  # an empty text never matches by text
    assert not memory.is_own("2", "mid.$x", "hello")
    again = Memory(tmp_path / "m.db")  # survives a restart
    assert again.utime("1") == 11


def test_memory_forgets_old_own_texts(tmp_path, monkeypatch):
    memory = Memory(tmp_path / "m.db")
    memory.add_sent("1", None, "hello")
    later = time.time() + OWN_WINDOW + 1
    monkeypatch.setattr(time, "time", lambda: later)
    assert not memory.is_own("1", "mid.$x", "hello")
    memory.prune()
    assert memory.db.execute("SELECT count(*) FROM sent").fetchone()[0] == 0


def test_delays_stay_in_range_and_budget():
    slept = []
    delays = Delays(ranges={"read": [2.0, 4.0], "click": [0.0, 0.0]}, sleep=slept.append)
    for _ in range(50):
        assert 2.0 <= delays.pick("read") <= 4.0
        assert delays.pick("read", weight=0.0) <= 2.0 + 0.3 * 2.0  # short text, short wait
    assert delays.pick("read", already=10) == 0.0  # time already spent counts
    delays("click")
    assert slept == []
    delays.budget_end = time.monotonic() + 5.0  # 4 s are kept back for the action itself
    delays("read")
    assert slept and slept[0] <= 1.0
    assert 1.5 <= Delays().pick("typing") <= 6.0  # a key the answer left out: the default


def test_newest():
    b = [{"dir": d, "n": n} for n, d in enumerate(["in", "out", "in", "in", "out"], 1)]
    assert [x["n"] for x in newest(b)] == [3, 4, 5]
    assert newest([{"dir": "out"}]) == []


def test_config_from_env(tmp_path):
    secret = tmp_path / "s.txt"
    secret.write_text("abc\n")
    config = Config.from_env({"FBWEB_PAGE_ID": "123", "FBWEB_SECRET_FILE": str(secret),
                              "FBWEB_BOT_URL": "http://bot.test/"})  # fmt: skip
    assert (config.secret, config.bot_url, config.page_id) == ("abc", "http://bot.test", "123")
    assert config.inbox_url.endswith("asset_id=123&mailbox_id=123")
    with pytest.raises(SystemExit):
        Config.from_env({"FBWEB_PAGE_ID": "abc", "FBWEB_SECRET": "x"})


@respx.mock
def test_bot_api_calls_carry_the_secret():
    api = BotApi(Config(bot_url="http://bot.test", page_id="123", secret="s3"))
    beat = respx.post(f"{URL}/heartbeat").respond(json={"mode": "test"})
    respx.post(f"{URL}/events").respond(json={"saved": True})
    respx.post(f"{URL}/commands/next").respond(json={"mode": "live", "command": None})
    respx.post(f"{URL}/commands/5/result").respond(409)  # the bot gave up: not an error
    respx.post(f"{URL}/commands/6/result").respond(500)
    respx.get(f"{URL}/media/7").respond(content=b"img", headers={"content-type": "image/png"})
    assert api.heartbeat({}) == {"mode": "test"}
    assert beat.calls[0].request.headers["x-fbweb-secret"] == "s3"
    assert api.events({}) is True
    assert api.next()["mode"] == "live"
    api.result(5, {"outcome": "ok"})
    with pytest.raises(httpx.HTTPStatusError):
        api.result(6, {"outcome": "ok"})
    assert api.media(7) == ("image/png", b"img")


def test_rate_limit_waits_when_full(monkeypatch):
    from app.fbweb import bridge as module

    waits = []
    monkeypatch.setattr(module.time, "sleep", waits.append)
    b = module.Bridge.__new__(module.Bridge)
    now = time.monotonic()
    b.sent_at = module.deque([now - 61] + [now - 1] * module.SENDS_PER_MINUTE)
    b.rate_limit()
    assert len(waits) == 1 and 58 <= waits[0] <= 60  # the oldest recent send ages out


def test_start_chrome(monkeypatch, tmp_path):
    from app.fbweb import bridge as module

    config = Config(bot_url="http://bot.test", page_id="123", secret="s",
                    profile=tmp_path / "profile", chrome="/bin/chrome")  # fmt: skip
    answers = [httpx.ConnectError("no"), httpx.ConnectError("no"), None, None]

    def get(*_a, **_k):
        answer = answers.pop(0)
        if answer is not None:
            raise answer

    started = []
    monkeypatch.setattr(module.httpx, "get", get)
    monkeypatch.setattr(module.time, "sleep", lambda s: None)
    monkeypatch.setattr(module.subprocess, "Popen", lambda args, **k: started.append(args))
    module.start_chrome(config)
    args = started[0]
    assert args[0] == "/bin/chrome" and "--remote-debugging-address=127.0.0.1" in args
    assert f"--user-data-dir={(tmp_path / 'profile').resolve()}" in args
    module.start_chrome(config)  # already running: nothing started
    assert len(started) == 1


def test_start_chrome_gives_up(monkeypatch, tmp_path):
    from app.fbweb import bridge as module

    def refuse(*_a, **_k):
        raise httpx.ConnectError("no")

    monkeypatch.setattr(module.httpx, "get", refuse)
    monkeypatch.setattr(module.time, "sleep", lambda s: None)
    monkeypatch.setattr(module.subprocess, "Popen", lambda args, **k: None)
    with pytest.raises(SystemExit):
        module.start_chrome(Config("http://b", "1", "s", profile=tmp_path / "p"))
