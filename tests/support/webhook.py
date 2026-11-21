"""Builders for Meta Messenger webhook events, and the X-Hub-Signature-256 signature.

Each builder returns one `messaging` item. `event(...)` wraps items in a webhook body.
Shapes follow design §7.2. All ids are fake.
"""

import hashlib
import hmac
import itertools
import json
import time

TEST_PAGE_ID = "100000000000001"
TEST_APP_ID = "200000000000002"
TEST_APP_SECRET = "test-app-secret"
# Meta's inbox (Business Suite) app. Its echoes are staff replies.
INBOX_APP_ID = "263902037430900"

_mids = itertools.count(1)


def now_ms() -> int:
    return int(time.time() * 1000)


def new_mid() -> str:
    return f"m_fake_{next(_mids)}"


def _item(psid: str, page_id: str, ts: int | None, *, echo: bool = False, **fields) -> dict:
    sender, recipient = (page_id, psid) if echo else (psid, page_id)
    return {
        "sender": {"id": sender},
        "recipient": {"id": recipient},
        "timestamp": now_ms() if ts is None else ts,
        **fields,
    }


def text(psid: str, body: str, *, mid=None, ts=None, page_id=TEST_PAGE_ID) -> dict:
    return _item(psid, page_id, ts, message={"mid": mid or new_mid(), "text": body})


def quick_reply(psid: str, payload: str, title="OK", *, mid=None, ts=None, page_id=TEST_PAGE_ID):
    message = {"mid": mid or new_mid(), "text": title, "quick_reply": {"payload": payload}}
    return _item(psid, page_id, ts, message=message)


def postback(psid: str, payload: str, title="Start", *, mid=None, ts=None, page_id=TEST_PAGE_ID):
    # Ice breakers, the persistent menu, and Get Started. mid=False leaves it out (design §7.2).
    body = {"title": title, "payload": payload}
    if mid is not False:
        body["mid"] = mid or new_mid()
    return _item(psid, page_id, ts, postback=body)


def attachment(
    psid: str, types=("image",), body: str | None = None, *, mid=None, ts=None, page_id=TEST_PAGE_ID
) -> dict:
    message = {
        "mid": mid or new_mid(),
        "attachments": [
            {"type": t, "payload": {"url": f"https://example.test/{t}"}} for t in types
        ],
    }
    if body is not None:
        message["text"] = body
    return _item(psid, page_id, ts, message=message)


def referral(psid: str, ref="ad", ad_id="300000000000003", *, ts=None, page_id=TEST_PAGE_ID):
    body = {"ref": ref, "ad_id": ad_id, "source": "ADS", "type": "OPEN_THREAD"}
    return _item(psid, page_id, ts, referral=body)


def bot_echo(
    psid: str, body: str, metadata=None, *, app_id=TEST_APP_ID, mid=None, ts=None,
    page_id=TEST_PAGE_ID,
) -> dict:  # fmt: skip
    message = {"is_echo": True, "app_id": int(app_id), "mid": mid or new_mid(), "text": body}
    if metadata is not None:
        message["metadata"] = metadata
    return _item(psid, page_id, ts, echo=True, message=message)


def bot_file_echo(
    psid: str, kind: str, metadata=None, *, app_id=TEST_APP_ID, mid=None, page_id=TEST_PAGE_ID
) -> dict:
    """The echo of a file bubble the bot sent (§27.4): attachments, no text."""
    attachment = {"type": kind, "payload": {"url": "https://lookaside.example/x"}}
    message = {"is_echo": True, "app_id": int(app_id), "mid": mid or new_mid(),
               "attachments": [attachment]}  # fmt: skip
    if metadata is not None:
        message["metadata"] = metadata
    return _item(psid, page_id, None, echo=True, message=message)


def staff_echo(
    psid: str, body: str, *, app_id=INBOX_APP_ID, mid=None, ts=None, page_id=TEST_PAGE_ID
) -> dict:
    return bot_echo(psid, body, app_id=app_id, mid=mid, ts=ts, page_id=page_id)


def event(*items: dict, page_id: str = TEST_PAGE_ID) -> dict:
    return {
        "object": "page",
        "entry": [{"id": page_id, "time": now_ms(), "messaging": list(items)}],
    }


def encode(body: dict) -> bytes:
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()


def sign(body: bytes, secret: str = TEST_APP_SECRET) -> str:
    """X-Hub-Signature-256 header value for a raw body."""
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def signed(body: dict, secret: str = TEST_APP_SECRET) -> tuple[bytes, dict]:
    """Raw body and headers ready to POST to the webhook."""
    raw = encode(body)
    return raw, {"Content-Type": "application/json", "X-Hub-Signature-256": sign(raw, secret)}
