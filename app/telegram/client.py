"""The customer bot's send calls for a Telegram Page (design §32.6).

Every send carries the Page's approved connection id, so it goes out as the business account.
Methods return the raw httpx.Response or raise an httpx error; app.telegram.errors turns either
into an outcome. The bot token is in the URL path, as the Bot API requires; the log scrub
removes it (§17.2).
"""

import json
import threading
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import undefer

from app.config import get_settings
from app.db.models.media import MediaFile
from app.db.models.pages import TelegramConnection
from app.db.session import transaction
from app.meta.errors import AUTH, PERMISSION, Outcome

SEND_TIMEOUT = 10.0
UPLOAD_TIMEOUT = 60.0  # a 25 MB video takes a while
# Content type: the Bot API method and its file field. MP3 and M4A both play as voice notes.
METHODS = {
    "image/jpeg": ("sendPhoto", "photo"),
    "image/png": ("sendPhoto", "photo"),
    "image/gif": ("sendAnimation", "animation"),
    "video/mp4": ("sendVideo", "video"),
    "audio/mpeg": ("sendVoice", "voice"),
    "audio/mp4": ("sendVoice", "voice"),
}


class NotReady(Exception):
    """The Page cannot send: no bot token, or no approved connection that is on."""

    def __init__(self, outcome: Outcome):
        super().__init__(outcome.reason)
        self.outcome = outcome


class Telegram:
    def __init__(self, http: httpx.Client, connection_id: str):
        self.http = http
        self.connection_id = connection_id

    def send_message(
        self, chat_id: str, text: str, quick_replies: list[dict] | None
    ) -> httpx.Response:
        body = {"business_connection_id": self.connection_id, "chat_id": chat_id, "text": text}
        if quick_replies:
            body["reply_markup"] = keyboard(quick_replies)
        return self.http.post("/sendMessage", json=body, timeout=SEND_TIMEOUT)

    def send_file(
        self, chat_id: str, media_id: int, file_id: str | None, quick_replies: list[dict] | None
    ) -> tuple[httpx.Response, str]:
        """One file bubble: by its saved file_id, or uploaded. Returns the response and the
        file field, whose file_id the caller saves after an upload."""
        content_type, data = _file(media_id, with_content=file_id is None)
        method, field = METHODS[content_type]
        body: dict[str, Any] = {"business_connection_id": self.connection_id, "chat_id": chat_id}
        if quick_replies:
            body["reply_markup"] = keyboard(quick_replies)
        if file_id is not None:
            body[field] = file_id
            return self.http.post(f"/{method}", json=body, timeout=SEND_TIMEOUT), field
        form = {k: json.dumps(v) if isinstance(v, dict) else v for k, v in body.items()}
        files = {field: (f"file{media_id}", data, content_type)}
        response = self.http.post(f"/{method}", data=form, files=files, timeout=UPLOAD_TIMEOUT)
        return response, field

    def read_message(self, chat_id: str, message_id: str) -> httpx.Response:
        """Mark the chat read up to this customer message (§32.7)."""
        body = {
            "business_connection_id": self.connection_id,
            "chat_id": chat_id,
            "message_id": int(message_id),
        }
        return self.http.post("/readBusinessMessage", json=body, timeout=SEND_TIMEOUT)


def keyboard(quick_replies: list[dict]) -> dict:
    """Messenger-style buttons as an inline keyboard, one per row; the payload is
    `BTN:<button id>` (at most 54 bytes, under Telegram's 64)."""
    return {
        "inline_keyboard": [
            [{"text": reply["title"], "callback_data": reply["payload"]}] for reply in quick_replies
        ]
    }


def message_id(response: httpx.Response) -> str | None:
    try:
        return str(response.json()["result"]["message_id"])
    except (ValueError, KeyError, TypeError):
        return None


def file_id(response: httpx.Response, field: str) -> str | None:
    """The file_id Telegram gave a sent file (a photo's largest size is last)."""
    try:
        found = response.json()["result"][field]
        found = found[-1] if isinstance(found, list) else found
        return str(found["file_id"])
    except (ValueError, KeyError, TypeError, IndexError):
        return None


def client(page_id: str) -> Telegram:
    """The client for a Telegram Page. Raises NotReady."""
    settings = get_settings()
    if not settings.telegram_customer_on:
        raise NotReady(Outcome(AUTH, "no_bot_token"))
    with transaction() as session:
        cid = session.scalar(
            select(TelegramConnection.id).where(
                TelegramConnection.page_id == page_id,
                TelegramConnection.status == "approved",
                TelegramConnection.is_enabled.is_(True),
            )
        )
    if cid is None:
        raise NotReady(Outcome(PERMISSION, "no_connection"))
    return Telegram(_http(), cid)


def _http() -> httpx.Client:
    """One HTTP client per bot token; a changed token gets a new one."""
    global _kept
    settings = get_settings()
    token = settings.telegram_customer_bot_token.get_secret_value()  # type: ignore[union-attr]
    with _LOCK:
        if _kept is not None and _kept[0] == token:
            return _kept[1]
        base = f"{settings.telegram_base_url.rstrip('/')}/bot{token}"
        old, _kept = _kept, (token, httpx.Client(base_url=base))
        made = _kept[1]
    if old is not None:
        old[1].close()
    return made


def _file(media_id: int, with_content: bool) -> tuple[str, bytes | None]:
    with transaction() as session:
        query = select(MediaFile).where(MediaFile.id == media_id)
        if with_content:
            query = query.options(undefer(MediaFile.content))
        row = session.scalar(query)
        if row is None:
            raise KeyError(media_id)
        return row.content_type, bytes(row.content) if with_content else None


_LOCK = threading.Lock()
_kept: tuple[str, httpx.Client] | None = None
