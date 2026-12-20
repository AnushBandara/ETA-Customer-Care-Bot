"""What the bridge does in the Business Suite inbox, with Playwright (plan §4.1, §5.2, §6).

Every screen part comes from selectors.py. `pause(key, weight, already)` is the random wait
of plan §5.4; tests pass one that does not wait.
"""

import random
import time
from collections.abc import Callable

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Locator, Page

from app.fbweb import selectors as sel

Pause = Callable[..., None]
WAIT_MS = 15_000  # finding a screen part
NEW_BUBBLE = 12.0  # seconds for a sent text to show with its real id
NEW_FILE = 20.0  # a file uploads first


class LoginNeeded(Exception):
    """Logged out, or a security check is showing."""


class ScreenChanged(Exception):
    """A screen part was not found where selectors.py says."""


class Unsure(Exception):
    """Typed and sent, but no new bubble showed: it may or may not have gone out."""


class Late(Exception):
    """Past the command's time before anything was typed: the bot has stopped waiting."""


def no_pause(key: str, weight: float = 1.0, already: float = 0.0) -> None:
    pass


class Inbox:
    def __init__(self, page: Page, url: str, pause: Pause = no_pause):
        self.page, self.url, self.pause = page, url, pause
        self.deadline: float | None = None  # monotonic; set by the bridge for each command
        self.opened_at: dict[str, float] = {}

    # ---- looking ------------------------------------------------------------------------

    def open(self) -> None:
        """Go to the Messenger inbox and wait for the chat list."""
        self.page.goto(self.url)
        self.wait_for(sel.ROW)

    def logged_in(self) -> bool:
        if any(hint in self.page.url for hint in sel.LOGIN_HINTS):
            return False
        return self.page.locator(sel.LOGIN_FORM).count() == 0

    def rows(self, limit: int = 20) -> list[dict]:
        return self.page.evaluate(sel.ROWS_JS, limit)

    def current(self) -> str | None:
        """The open chat, from its links on the screen: since 2026-12-20 the address no longer
        changes when a chat is clicked, and a chat opened by its address stays empty."""
        return self.page.evaluate(sel.OPEN_CHAT_JS)

    def bubbles(self) -> list[dict]:
        found = self.page.evaluate(sel.BUBBLES_JS)
        if found is None:
            raise ScreenChanged("message list")
        return found

    def open_chat(self, psid: str) -> None:
        if not self.logged_in():
            raise LoginNeeded("chat")
        if self.current() == psid and self.page.locator(sel.BUBBLE).count():
            return  # open and loaded (a chat opened by its address shows its links but no bubbles)
        self.pause("open_chat")
        row = self.page.locator(sel.ROW_OF.format(psid=psid)).first
        if not row.count():  # ponytail: only the loaded rows; scroll or search if chats get lost
            raise self._why("chat in the list")
        self.click(row)
        try:
            opened = f"(id) => ({sel.OPEN_CHAT_JS})() === id"
            self.page.wait_for_function(opened, arg=psid, timeout=WAIT_MS)
        except PlaywrightError as exc:
            raise self._why("chat") from exc
        self.opened_at[psid] = time.monotonic()

    # ---- doing --------------------------------------------------------------------------

    def send_text(self, psid: str, text: str) -> str:
        """Type and send one bubble. Returns its message id."""
        self.open_chat(psid)
        before = {b["mid"] for b in self.bubbles()}
        box = self.page.get_by_role(sel.COMPOSER_ROLE).first
        if not box.count():
            raise self._why("reply box")
        self.pause("read", already=time.monotonic() - self.opened_at.get(psid, 0.0))
        self.in_time()
        self.click(box)
        self.pause("typing", weight=min(1.0, len(text) / 200))
        lines = text.split("\n")
        for n, line in enumerate(lines):
            if line:
                self.page.keyboard.insert_text(line)  # Sinhala, emoji, U+200B go in exactly
            if n < len(lines) - 1:
                self.page.keyboard.press("Shift+Enter")
        self.page.keyboard.press("Enter")
        return self.wait_new(before, NEW_BUBBLE)

    def send_file(
        self, psid: str, path: str, after_text: str | None = None
    ) -> tuple[str, str | None]:
        """Attach and send one file (the Send button: Enter does not send video or audio);
        then the button list as one more bubble. Returns both message ids."""
        self.open_chat(psid)
        before = {b["mid"] for b in self.bubbles()}
        attach = self.page.get_by_label(sel.ATTACH).first
        if not attach.count():
            raise self._why("attach button")
        self.pause("read", already=time.monotonic() - self.opened_at.get(psid, 0.0))
        self.in_time()  # before the file is attached: a staged file would stay behind
        with self.page.expect_file_chooser(timeout=WAIT_MS) as chooser:
            self.click(attach)
        chooser.value.set_files(path)
        self.pause("click")
        send = self.page.get_by_label(sel.SEND, exact=True).first
        try:
            send.wait_for(timeout=WAIT_MS)
        except PlaywrightError as exc:
            raise self._why("send button") from exc
        self.click(send)
        mid = self.wait_new(before, NEW_FILE)
        if not after_text:
            return mid, None
        self.pause("bubble")
        self.deadline = None  # the file went: the list follows even when late
        return mid, self.send_text(psid, after_text)

    def wait_new(self, before: set[str], seconds: float) -> str:
        """The new outgoing bubble's real id (`mid.…`), once it has one."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            for b in self.bubbles():
                if b["dir"] == "out" and b["mid"] not in before and b["mid"].startswith("mid."):
                    return b["mid"]
            time.sleep(0.3)
        raise Unsure("no new bubble")

    def mark_read(self) -> None:
        """After a reply: opening a chat does not mark it read (S30.1 check 5)."""
        button = self.page.get_by_role("button", name=sel.MARK_READ, exact=True)
        if button.count():
            self.pause("click")
            self.click(button.first)

    def mark_handoff(self, psid: str) -> None:
        """Mark the chat unread and add the Human Needed label (plan §6)."""
        self.open_chat(psid)
        unread = self.page.get_by_role("button", name=sel.MARK_UNREAD, exact=True)
        if unread.count():
            self.pause("click")
            self.click(unread.first)
        if self.has_label():
            return
        box = self.page.get_by_placeholder(sel.ADD_LABEL, exact=True).first
        try:  # the right panel loads a moment after the chat (S30.10)
            box.wait_for(timeout=WAIT_MS)
        except PlaywrightError as exc:
            raise self._why("label box") from exc
        self.pause("click")
        self.click(box)
        self.page.keyboard.insert_text(sel.HUMAN_NEEDED)
        self.page.keyboard.press("Enter")
        try:
            self.label_chip().wait_for(timeout=WAIT_MS)
        except PlaywrightError as exc:
            raise self._why("label") from exc

    def label_remove(self, psid: str) -> None:
        self.open_chat(psid)
        if self.has_label():
            self.pause("click")
            if not self.page.evaluate(sel.CLEAR_LABEL_JS, sel.HUMAN_NEEDED):
                raise self._why("label remove button")
            try:
                self.label_chip().wait_for(state="detached", timeout=WAIT_MS)
            except PlaywrightError as exc:
                raise self._why("label still there") from exc

    def label_chip(self) -> Locator:
        return self.page.get_by_role("button", name=sel.HUMAN_NEEDED, exact=True).first

    def has_label(self) -> bool:
        return self.label_chip().count() > 0

    # ---- helpers ------------------------------------------------------------------------

    def in_time(self) -> None:
        if self.deadline is not None and time.monotonic() > self.deadline:
            raise Late()

    def wait_for(self, selector: str) -> None:
        try:
            self.page.wait_for_selector(selector, timeout=WAIT_MS)
        except PlaywrightError as exc:
            raise self._why(selector) from exc

    def click(self, target: Locator) -> None:
        """Move the mouse there in a few small steps, then click (plan §5.4)."""
        box = target.bounding_box()
        if box:
            self.page.mouse.move(
                box["x"] + box["width"] * random.uniform(0.3, 0.7),  # noqa: S311 (not security)
                box["y"] + box["height"] * random.uniform(0.3, 0.7),  # noqa: S311
                steps=random.randint(4, 12),  # noqa: S311
            )
        target.click()

    def _why(self, part: str) -> Exception:
        return LoginNeeded(part) if not self.logged_in() else ScreenChanged(part)
