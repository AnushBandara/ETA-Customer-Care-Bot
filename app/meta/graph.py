"""Meta Graph API client (design §12.3, §13.3, §13.4, §26.2, MSG-05, MSG-07).

Every method returns the raw httpx.Response or raises an httpx error. app.meta.errors turns
either into an outcome, so callers decide what a failure means. The token goes in the
Authorization header, never in a URL, so it cannot reach a log line. Each Page has its own
token, stored encrypted; `graph(page_id)` builds that Page's client.
"""

import json
import threading
from typing import Any

import httpx
from sqlalchemy import select

from app.config import get_settings
from app.db.models.pages import Page
from app.db.session import transaction
from app.meta.tokens import decrypt

# The webhook fields the app subscribes a Page to (design §7.2, §26.3).
SUBSCRIBED_FIELDS = "messages,messaging_postbacks,messaging_referrals,message_echoes"

SEND_TIMEOUT = 10.0
PROFILE_TIMEOUT = 2.0  # a slow lookup must not delay a reply beyond this (MSG-07)
DEFAULT_TIMEOUT = 10.0
UPLOAD_TIMEOUT = 60.0  # a 25 MB video takes a while (§27.3)


class Graph:
    def __init__(self, base_url: str, version: str, token: str, page_id: str):
        self.page_id = page_id
        self.client = httpx.Client(
            base_url=f"{base_url.rstrip('/')}/{version}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=DEFAULT_TIMEOUT,
        )

    def send_message(
        self, psid: str, text: str, quick_replies: list[dict] | None, metadata: str
    ) -> httpx.Response:
        message: dict[str, Any] = {"text": text, "metadata": metadata}
        if quick_replies:
            message["quick_replies"] = quick_replies
        body = {"recipient": {"id": psid}, "messaging_type": "RESPONSE", "message": message}
        return self.client.post("/me/messages", json=body, timeout=SEND_TIMEOUT)

    def send_attachment(
        self, psid: str, kind: str, attachment_id: str, quick_replies: list[dict] | None,
        metadata: str,
    ) -> httpx.Response:  # fmt: skip
        """One file bubble, by Meta's saved copy (§27.4)."""
        message: dict[str, Any] = {
            "attachment": {"type": kind, "payload": {"attachment_id": attachment_id}},
            "metadata": metadata,
        }
        if quick_replies:
            message["quick_replies"] = quick_replies
        body = {"recipient": {"id": psid}, "messaging_type": "RESPONSE", "message": message}
        return self.client.post("/me/messages", json=body, timeout=SEND_TIMEOUT)

    def upload_attachment(
        self, kind: str, filename: str, content_type: str, data: bytes
    ) -> httpx.Response:
        """Save a file with Meta for reuse; the answer holds its attachment_id (§27.3)."""
        message = {"attachment": {"type": kind, "payload": {"is_reusable": True}}}
        return self.client.post(
            f"/{self.page_id}/message_attachments",
            data={"message": json.dumps(message)},
            files={"filedata": (filename, data, content_type)},
            timeout=UPLOAD_TIMEOUT,
        )

    def get_first_name(self, psid: str) -> httpx.Response:
        return self.client.get(f"/{psid}", params={"fields": "first_name"}, timeout=PROFILE_TIMEOUT)

    def list_labels(self, after: str | None = None) -> httpx.Response:
        params = {"fields": "page_label_name", "limit": 100}
        if after:
            params["after"] = after  # the next page's cursor
        return self.client.get(f"/{self.page_id}/custom_labels", params=params)

    def create_label(self, name: str) -> httpx.Response:
        return self.client.post(f"/{self.page_id}/custom_labels", json={"page_label_name": name})

    def add_label(self, label_id: str, psid: str) -> httpx.Response:
        return self.client.post(f"/{label_id}/label", json={"user": psid})

    def remove_label(self, label_id: str, psid: str) -> httpx.Response:
        return self.client.delete(f"/{label_id}/label", params={"user": psid})

    def set_messenger_profile(self, body: dict) -> httpx.Response:
        return self.client.post("/me/messenger_profile", json=body)

    def whoami(self) -> httpx.Response:
        """The Page the token belongs to: {"id", "name"} (§26.3)."""
        return self.client.get("/me", params={"fields": "id,name"})

    def subscribe(self) -> httpx.Response:
        return self.client.post(
            f"/{self.page_id}/subscribed_apps", json={"subscribed_fields": SUBSCRIBED_FIELDS}
        )

    def unsubscribe(self) -> httpx.Response:
        return self.client.delete(f"/{self.page_id}/subscribed_apps")


def client_for(token: str, page_id: str = "me") -> Graph:
    """A client for a token that is not saved yet, such as one an admin is adding."""
    settings = get_settings()
    return Graph(settings.graph_base_url, settings.graph_api_version, token, page_id)


def graph(page_id: str) -> Graph:
    """The client for a connected Page. Reads its token each call, so a replaced token is
    used at once. One client per Page is kept; a replaced one is closed. Tests replace this
    function.

    ponytail: one small query per Graph call; resolve the client once per job if Graph calls
    ever become frequent enough for it to matter.
    """
    with transaction() as session:
        blob = session.scalar(select(Page.token_encrypted).where(Page.id == page_id))
    blob = bytes(blob) if blob is not None else None
    with _LOCK:
        kept = _CLIENTS.get(page_id)
        if kept is not None and kept[0] == blob:
            return kept[1]
    client = client_for(decrypt(blob) if blob is not None else "", page_id)
    with _LOCK:
        old = _CLIENTS.get(page_id)
        _CLIENTS[page_id] = (blob, client)
    if old is not None:
        old[1].client.close()  # its connections; a call still using it gets an httpx error
    return client


def forget_clients() -> None:
    """Close every kept client (tests, and after a restore)."""
    with _LOCK:
        kept = list(_CLIENTS.values())
        _CLIENTS.clear()
    for _, client in kept:
        client.client.close()


_LOCK = threading.Lock()
_CLIENTS: dict[str, tuple[bytes | None, Graph]] = {}
