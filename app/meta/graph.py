"""Meta Graph API client (design §12.3, §13.3, §13.4, MSG-05, MSG-07).

Every method returns the raw httpx.Response or raises an httpx error. app.meta.errors turns
either into an outcome, so callers decide what a failure means. The token goes in the
Authorization header, never in a URL, so it cannot reach a log line.
"""

from functools import cache
from typing import Any

import httpx

from app.config import get_settings

SEND_TIMEOUT = 10.0
PROFILE_TIMEOUT = 2.0  # a slow lookup must not delay a reply beyond this (MSG-07)
DEFAULT_TIMEOUT = 10.0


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


@cache
def graph() -> Graph:
    """The client for the configured Page. Tests replace this function."""
    settings = get_settings()
    token = settings.meta_page_access_token
    return Graph(
        settings.graph_base_url,
        settings.graph_api_version,
        token.get_secret_value() if token else "",
        settings.meta_page_id,
    )
