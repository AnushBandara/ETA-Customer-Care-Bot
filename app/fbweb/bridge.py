"""The browser bridge (design §33, plan §4, §5): it reads the Business Suite inbox in a
normal Chrome window and does the bot's commands there. It runs outside Docker, on the
computer with Chrome:

    python -m app.fbweb.bridge login   # open the window; a person logs in once
    python -m app.fbweb.bridge         # run

Settings (environment or .env): FBWEB_BOT_URL (http://localhost:8001 on the same computer),
FBWEB_PAGE_ID, and FBWEB_SECRET or FBWEB_SECRET_FILE (default secrets/fbweb_secret.txt).
It never logs customer names or message text.
"""

import logging
import mimetypes
import os
import random
import subprocess
import sys
import tempfile
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from app.fbweb import selectors as sel
from app.fbweb.inbox import Inbox, Late, LoginNeeded, ScreenChanged, Unsure
from app.fbweb.memory import Memory

log = logging.getLogger("fbweb.bridge")

BEAT_EVERY = 30.0  # seconds between heartbeats
RUN_BUDGET = 22.0  # a send must finish well inside the bot's 25 s (commands.RUN_LIMIT)
SCREEN_STRIKES = 3  # screen parts missing this many times in a row: report "broken"
SENDS_PER_MINUTE = 20  # plan §5.2
QUIET_BEFORE_BREAK = 30.0  # no break right after a command: a reply may follow
MAX_BUBBLES = 50  # per events request (events.ChatRead)
SENDS = ("send_text", "send_test", "send_file")
MAX_TEXT, MAX_NAME = 5000, 200  # what the bot takes (app/fbweb/events.py); longer is cut
SETTLE = 10  # seconds: a chat that changed this recently is read again (same time, more bubbles)
# The bot's defaults (commands.DEFAULT_DELAYS); the heartbeat answer replaces them.
DEFAULT_DELAYS = {
    "click": [0.4, 1.5], "open_chat": [1.0, 4.0], "read": [2.0, 8.0], "typing": [1.5, 6.0],
    "bubble": [1.0, 3.0], "inbox": [2.0, 5.0], "break_every": [1200.0, 2400.0],
    "break_for": [30.0, 120.0],
}  # fmt: skip
CHROME = {
    "darwin": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "win32": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
}


@dataclass
class Config:
    bot_url: str
    page_id: str
    secret: str
    profile: Path = Path("secrets/fbweb-profile")
    port: int = 9333
    chrome: str = CHROME.get(sys.platform, "google-chrome")

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        env = dict(os.environ if env is None else env)
        secret = (
            env.get("FBWEB_SECRET")
            or Path(env.get("FBWEB_SECRET_FILE", "secrets/fbweb_secret.txt")).read_text().strip()
        )
        page_id = env.get("FBWEB_PAGE_ID", "")
        if not page_id.isdigit() or not secret:
            raise SystemExit("Set FBWEB_PAGE_ID (the Facebook Page id) and FBWEB_SECRET.")
        return cls(
            bot_url=env.get("FBWEB_BOT_URL", "http://localhost:8001").rstrip("/"),
            page_id=page_id,
            secret=secret,
            profile=Path(env.get("FBWEB_PROFILE", "secrets/fbweb-profile")),
            port=int(env.get("FBWEB_CDP_PORT", "9333")),
            chrome=env.get("FBWEB_CHROME", CHROME.get(sys.platform, "google-chrome")),
        )

    @property
    def inbox_url(self) -> str:
        return sel.INBOX_URL.format(page=self.page_id)


class BotApi:
    """The bot's /webhooks/fbweb/<page>/… endpoints, with the shared secret."""

    def __init__(self, config: Config, client: httpx.Client | None = None):
        self.http = client or httpx.Client(
            base_url=f"{config.bot_url}/webhooks/fbweb/{config.page_id}",
            headers={"X-Fbweb-Secret": config.secret},
            timeout=10,
        )

    def heartbeat(self, report: dict) -> dict:
        return self._ok(self.http.post("/heartbeat", json=report)).json()

    def events(self, chat: dict) -> bool:
        return self._ok(self.http.post("/events", json=chat)).json()["saved"]

    def next(self) -> dict:
        return self._ok(self.http.post("/commands/next")).json()

    def result(self, command_id: int, body: dict) -> None:
        response = self.http.post(f"/commands/{command_id}/result", json=body)
        if response.status_code != 409:  # 409: the bot already gave up on it
            self._ok(response)

    def media(self, command_id: int) -> tuple[str, bytes]:
        response = self._ok(self.http.get(f"/media/{command_id}"))
        return response.headers.get("content-type", ""), response.content

    @staticmethod
    def _ok(response: httpx.Response) -> httpx.Response:
        response.raise_for_status()
        return response


@dataclass
class Delays:
    """Random waits (plan §5.4). Inside a command they never run past its budget."""

    ranges: dict[str, list[float]] = field(default_factory=lambda: dict(DEFAULT_DELAYS))
    sleep: Any = time.sleep
    budget_end: float | None = None

    def pick(self, key: str, weight: float = 1.0, already: float = 0.0) -> float:
        low, high = self.ranges.get(key, DEFAULT_DELAYS[key])
        top = low + (high - low) * max(0.3, min(1.0, weight))
        return max(0.0, random.uniform(low, top) - already)  # noqa: S311 (not security)

    def __call__(self, key: str, weight: float = 1.0, already: float = 0.0) -> None:
        seconds = self.pick(key, weight, already)
        if self.budget_end is not None:
            seconds = min(seconds, max(0.0, self.budget_end - time.monotonic() - 4.0))
        if seconds:
            self.sleep(seconds)


class Bridge:
    def __init__(self, api: BotApi, inbox: Inbox, memory: Memory, delays: Delays):
        self.api, self.inbox, self.memory, self.delays = api, inbox, memory, delays
        self.session = uuid.uuid4().hex  # new on every start: the bot goes back to test
        self.mode, self.test_psid = "off", None
        self.state, self.error = "ok", None
        self.chats: list[dict] = []
        self.inbox_at: str | None = None
        self.last_beat = float("-inf")
        self.last_command = float("-inf")
        self.next_break = time.monotonic() + delays.pick("break_every")
        self.strikes = 0
        self.struck = None  # the last command that found a screen part missing
        self.sent_at: deque[float] = deque()

    # ---- the loop -----------------------------------------------------------------------

    def step(self) -> float:
        """One turn of the loop. Returns how long to wait before the next."""
        if time.monotonic() - self.last_beat >= BEAT_EVERY:
            self.beat()
        if self.mode == "off":
            return self.delays.pick("inbox")
        if self.full():  # take no command until a send ages out; keep reading
            self.read_inbox()
            return self.delays.pick("inbox")
        got = self.api.next()
        self.set_mode(got["mode"], self.test_psid)
        if got["command"]:
            self.run(got["command"])
            return 0.0
        if self.break_due():
            self.take_break()
            return 0.0
        self.read_inbox()
        return self.delays.pick("inbox")

    def beat(self) -> None:
        answer = self.api.heartbeat({
            "session": self.session, "state": self.state, "error": self.error,
            "inbox_at": self.inbox_at, "chats": self.chats,
        })  # fmt: skip
        self.last_beat = time.monotonic()
        self.delays.ranges = answer.get("delays") or self.delays.ranges
        self.set_mode(answer["mode"], answer.get("test_psid"))

    def set_mode(self, mode: str, test_psid: str | None) -> None:
        if mode != self.mode and mode in ("test", "live"):
            self.baseline()  # only changes after this count (plan §4.4 step 6)
        self.mode, self.test_psid = mode, test_psid

    def baseline(self) -> None:
        for row in self.inbox.rows():
            self.memory.set_utime(row["psid"], row["utime"])

    # ---- reading ------------------------------------------------------------------------

    def read_inbox(self) -> None:
        if not self.inbox.logged_in():
            self.state = "login_needed"
            return
        try:
            rows = self.inbox.rows()
            self.chats = [{"psid": r["psid"], "name": r["name"], "at": r["utime"]} for r in rows]
            for row in rows:
                if self.mode == "test" and row["psid"] != self.test_psid:
                    continue  # staff answer the other chats by hand
                if self.memory.utime(row["psid"]) != row["utime"]:
                    try:
                        self.read_chat(row)
                    except httpx.HTTPStatusError as exc:  # one bad chat never blocks the rest
                        log.warning("chat not taken in: %s", exc.response.status_code)
        except LoginNeeded:
            self.state = "login_needed"
            return
        except ScreenChanged as exc:
            self.strike(str(exc))
            return
        self.inbox_at = datetime.now(UTC).isoformat()
        self.state, self.error, self.strikes = "ok", None, 0

    def read_chat(self, row: dict) -> None:
        psid = row["psid"]
        self.inbox.open_chat(psid)
        bubbles = self.inbox.bubbles()
        real = [b for b in bubbles if b["mid"].startswith("mid.")]
        if self.memory.knows_chat(psid):
            seen = self.memory.seen(psid)
            new = [b for b in real if b["mid"] not in seen]
        else:  # first look at this chat: only its newest customer messages are new
            new = newest(real)
            self.memory.mark_seen(psid, [b["mid"] for b in real if b not in new])
        for start in range(0, len(new), MAX_BUBBLES):
            part = new[start : start + MAX_BUBBLES]
            chat = {"psid": psid, "name": row["name"][:MAX_NAME], "bubbles": [
                {**b, "text": b["text"][:MAX_TEXT], "from_bot": b["dir"] == "out"
                 and self.memory.is_own(psid, b["mid"], b["text"])}
                for b in part
            ]}  # fmt: skip
            self.api.events(chat)  # raises on failure: read again next turn
            self.memory.mark_seen(psid, [b["mid"] for b in part])
        settled = time.time() - row["utime"] >= SETTLE  # a photo's caption shows a moment later
        if len(real) == len(bubbles) and settled:  # else look again next turn
            self.memory.set_utime(psid, row["utime"])

    # ---- commands -----------------------------------------------------------------------

    def run(self, command: dict) -> None:
        self.delays.budget_end = self.inbox.deadline = time.monotonic() + RUN_BUDGET
        try:
            result = self.do(command)
        finally:
            self.delays.budget_end = self.inbox.deadline = None
            self.last_command = time.monotonic()
        log.info("command %s %s: %s", command["id"], command["kind"], result["outcome"])
        self.api.result(command["id"], result)

    def do(self, command: dict) -> dict:
        kind, payload = command["kind"], command["payload"]
        psid = payload["psid"]
        try:
            if kind in SENDS:
                self.sent_at.append(time.monotonic())
                if not self.memory.knows_chat(psid):  # older messages there are not new
                    self.inbox.open_chat(psid)  # (a test reply once handed old ones to staff)
                    real = [b["mid"] for b in self.inbox.bubbles() if b["mid"].startswith("mid.")]
                    self.memory.mark_seen(psid, real)
                mid = self.send(command)
                self.inbox.mark_read()
                outcome = {"outcome": "ok", "mid": mid}
            elif kind == "mark_handoff":
                self.inbox.mark_handoff(psid)
                outcome = {"outcome": "ok"}
            elif kind == "label_remove":
                self.inbox.label_remove(psid)
                outcome = {"outcome": "ok"}
            else:
                return {"outcome": "failed", "reason": f"unknown kind {kind}"}
        except LoginNeeded as exc:
            self.state = "login_needed"
            return {"outcome": "auth", "reason": f"login needed at {exc}"}
        except ScreenChanged as exc:  # a retry of the same command counts once (S30.10)
            again = command["id"] == self.struck
            self.struck = command["id"]
            broken = self.state == "broken" if again else self.strike(str(exc))
            return {"outcome": "permission" if broken else "failed", "reason": f"not found: {exc}"}
        except Unsure:
            return {"outcome": "uncertain", "reason": "no new bubble"}
        except Late:  # nothing typed; the bot hands the chat to staff
            return {"outcome": "failed", "reason": "late: nothing typed"}
        except Exception as exc:  # anything else: a send may have gone out
            log.warning("command %s failed: %s", command["id"], type(exc).__name__)
            return {"outcome": "uncertain" if kind in SENDS else "failed",
                    "reason": type(exc).__name__}  # fmt: skip
        self.strikes = 0
        return outcome

    def send(self, command: dict) -> str:
        payload, psid = command["payload"], command["payload"]["psid"]
        if command["kind"] != "send_file":
            self.memory.add_sent(psid, None, payload["text"])  # an echo counts as the bot's
            mid = self.inbox.send_text(psid, payload["text"])
            self.memory.add_sent(psid, mid, payload["text"])
            return mid
        content_type, content = self.api.media(command["id"])
        suffix = mimetypes.guess_extension(content_type.split(";")[0]) or ""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / f"file{suffix}"
            path.write_bytes(content)
            after = payload.get("after_text")
            if after:
                self.memory.add_sent(psid, None, after)
            mid, list_mid = self.inbox.send_file(psid, str(path), after)
        self.memory.add_sent(psid, mid, "")
        if list_mid:  # known by its id, not only by its text (S30.10 review)
            self.memory.add_sent(psid, list_mid, after)
        return mid

    def full(self) -> bool:
        """20 sends in the last minute. Checked before a command is taken: waiting after
        would run past the bot's limit, and it would hand the chat to staff (S30.10)."""
        now = time.monotonic()
        while self.sent_at and now - self.sent_at[0] > 60:
            self.sent_at.popleft()
        return len(self.sent_at) >= SENDS_PER_MINUTE

    def strike(self, part: str) -> bool:
        """A screen part was missing. Three in a row: report broken (WEB_BROKEN)."""
        self.strikes += 1
        self.error = f"not found: {part}"[:200]
        if self.strikes >= SCREEN_STRIKES:
            self.state = "broken"
        return self.state == "broken"

    # ---- breaks -------------------------------------------------------------------------

    def break_due(self) -> bool:
        now = time.monotonic()
        return now >= self.next_break and now - self.last_command >= QUIET_BEFORE_BREAK

    def take_break(self) -> None:
        """No reading or sending for a while; the heartbeat goes on (plan §5.4)."""
        end = time.monotonic() + self.delays.pick("break_for")
        while time.monotonic() < end:
            self.delays.sleep(min(BEAT_EVERY, max(0.0, end - time.monotonic())))
            self.beat()
        self.next_break = time.monotonic() + self.delays.pick("break_every")


def newest(bubbles: list[dict]) -> list[dict]:
    """On a first look: the customer's last run of messages and everything after it (a bot
    reply or a staff message that followed)."""
    last_in = max((n for n, b in enumerate(bubbles) if b["dir"] == "in"), default=None)
    if last_in is None:
        return []
    start = last_in
    while start > 0 and bubbles[start - 1]["dir"] == "in":
        start -= 1
    return bubbles[start:]


# ---- running it ---------------------------------------------------------------------------


def start_chrome(config: Config) -> None:
    """Start the installed Chrome normally, with the bridge's own profile and a debugging
    port on this computer only, unless it is already running (plan §4)."""
    try:
        httpx.get(f"http://127.0.0.1:{config.port}/json/version", timeout=2)
        return
    except httpx.HTTPError:
        pass
    config.profile.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(  # noqa: S603 (fixed arguments, no shell)
        [
            config.chrome,
            f"--user-data-dir={config.profile.resolve()}",
            f"--remote-debugging-port={config.port}",
            "--remote-debugging-address=127.0.0.1",
            "--no-first-run",
            "--no-default-browser-check",
            config.inbox_url,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(30):
        time.sleep(1)
        try:
            httpx.get(f"http://127.0.0.1:{config.port}/json/version", timeout=2)
            return
        except httpx.HTTPError:
            continue
    raise SystemExit("Chrome did not start. Check FBWEB_CHROME.")


def run(config: Config) -> None:  # pragma: no cover - needs a real Chrome and a bot
    from playwright.sync_api import sync_playwright

    start_chrome(config)
    with sync_playwright() as playwright:
        context = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{config.port}").contexts[
            0
        ]
        page = context.pages[0] if context.pages else context.new_page()
        delays = Delays()
        inbox = Inbox(page, config.inbox_url, pause=delays)
        inbox.open()
        bridge = Bridge(BotApi(config), inbox, Memory(config.profile.parent / "fbweb-memory.db"),
                        delays)  # fmt: skip
        log.info("bridge started for Page %s", config.page_id)
        while True:
            try:
                wait = bridge.step()
            except Exception as exc:  # the bot or the screen hiccupped: try again shortly
                log.warning("bridge step failed: %s", type(exc).__name__)
                wait = 5.0
            bridge.memory.prune()
            time.sleep(wait)


def main(argv: list[str]) -> None:  # pragma: no cover - the command line
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = Config.from_env()
    if argv[:1] == ["login"]:
        start_chrome(config)
        print("Log in to the staff account in the Chrome window, enter any code Facebook asks")
        print("for, and open the Page's Messenger inbox once. Then close this and run the bridge.")
        return
    run(config)


if __name__ == "__main__":  # pragma: no cover
    main(sys.argv[1:])
