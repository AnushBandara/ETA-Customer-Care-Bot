"""The whole app running in Compose on the test stack, with fake Meta, AI Gateway, and
Telegram (plan S18.2, design §21.2). Start it with `make acceptance` (or `make stack-up`,
then `ACCEPTANCE=1 pytest tests/acceptance`). Without ACCEPTANCE=1 these tests are skipped,
so a plain `pytest` never needs the stack; `make ci` always sets it.

Tests talk to the running services only through their ports: signed webhooks in, the fakes'
recorded calls out, and the test database for state. Each test uses its own PSIDs.
"""

import os
import time
from collections.abc import Callable

import httpx
import pytest

from tests.support import flow
from tests.support import webhook as wh
from tests.support.flow import PAGE, sql
from tests.support.servers import FakeServer

WEBHOOK = "http://127.0.0.1:55001/webhooks/meta"
DASHBOARD = "http://127.0.0.1:55000"
META = FakeServer("http://127.0.0.1:55081")
GATEWAY = FakeServer("http://127.0.0.1:55082")
TELEGRAM = FakeServer("http://127.0.0.1:55083")
ECHO_URL = "http://webhook:8001/webhooks/meta"  # inside the Compose network

SPECS = {
    "T_HELLO": {
        "variants": {
            "si": {"text": "හායි {first_name}", "text_no_name": "හායි"},
            "si-Latn": {"text": "Hari {first_name}, link eka", "text_no_name": "Hari, link eka"},
            "en": {"text": "Hi {first_name}, here", "text_no_name": "Hi, here"},
        },
        "triggers": [{"phrase": "link eka ewanna"}, {"phrase": "send the link please"}],
        "buttons": [{"button_id": "T_MORE", "labels": {"si": "තව", "si-Latn": "Thawa",
                                                       "en": "More"}, "target_key": "T_PLAIN"}],
    },
    "T_PLAIN": {
        "variants": {"si": {"text": "මෙන්න"}, "si-Latn": {"text": "Menna"},
                     "en": {"text": "Here it is"}},
        "triggers": [{"phrase": "plain please"}],
    },
    "T_MODEL": {
        "model_available": True,
        "description": "Explains how to start playing when the customer asks how to begin.",
        "variants": {"si-Latn": {"text": "Patan ganna"}, "en": {"text": "Start like this"}},
    },
}  # fmt: skip


def wait(check: Callable[[], object], timeout: float = 25.0, what: str = "") -> object:
    """Poll until `check()` is truthy; return its value."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if value := check():
            return value
        time.sleep(0.2)
    raise AssertionError(f"timed out waiting for {what or check}")


def busy() -> int:
    """Jobs due for any test Page (several Pages: T18)."""
    return sql(
        "SELECT count(*) FROM jobs j JOIN conversations c ON c.id = j.conversation_id "
        "WHERE j.status IN ('pending', 'claimed') AND j.due_at < now() + interval '10 seconds'"
    ).scalar()


def settle() -> None:
    """Wait until the workers have finished everything due for the test Pages."""
    time.sleep(2.0)  # the debounce, so a just-posted turn has its job
    wait(lambda: busy() == 0, what="the workers to finish")


def post(*items, secret: str = wh.TEST_APP_SECRET) -> httpx.Response:
    page = items[0]["recipient"]["id"] if items else PAGE  # the Page the items were made for
    raw, headers = wh.signed(wh.event(*items, page_id=page), secret)
    return httpx.post(WEBHOOK, content=raw, headers=headers, timeout=10)


def sends(psid: str) -> list[dict]:
    calls = META.calls("/me/messages")
    return [c for c in calls if c["body"].get("recipient", {}).get("id") == psid
            and "message" in c["body"]]  # fmt: skip


def texts(psid: str) -> list[str]:
    return [c["body"]["message"]["text"] for c in sends(psid)]


def decisions(psid: str):
    return flow.decisions(psid)


@pytest.fixture(autouse=True)
def stack():
    if os.environ.get("ACCEPTANCE") != "1":
        pytest.skip("acceptance tests need the running stack: make acceptance")
    META.reset()
    META.configure(echo_url=ECHO_URL)
    GATEWAY.reset()
    TELEGRAM.reset()
    with flow.cleaned():
        sql("INSERT INTO model_prices VALUES ('test-v1', 'test-model', 1000000, 4000000, now()) "
            "ON CONFLICT DO NOTHING")  # fmt: skip
        try:
            yield flow.make_catalog(SPECS)
        finally:
            settle()
