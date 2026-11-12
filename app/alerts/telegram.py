"""Telegram alerts to the private staff group (design §17.5).

Callers pass only the fixed words of app.alerts.wording, counts, ages, and times: never
customer text, names, PSIDs, or links that carry identifiers.
"""

import httpx

from app.config import get_settings

TIMEOUT = 10.0


class TelegramError(RuntimeError):
    """The message was not delivered. The text never includes the URL, which holds the token."""


def configured() -> bool:
    settings = get_settings()
    token = settings.telegram_bot_token
    return bool(token and token.get_secret_value() and settings.telegram_chat_id)


def send(text: str) -> bool:
    """Send one message. False when Telegram is not configured (development); raises
    TelegramError when it is configured but the message did not go through."""
    if not configured():
        return False
    settings = get_settings()
    url = f"{settings.telegram_base_url}/bot{settings.telegram_bot_token.get_secret_value()}"
    try:
        response = httpx.post(
            f"{url}/sendMessage",
            json={"chat_id": settings.telegram_chat_id, "text": text},
            timeout=TIMEOUT,
        )
    except httpx.HTTPError as exc:
        raise TelegramError(f"Telegram unreachable: {type(exc).__name__}") from None
    if response.status_code != 200:
        raise TelegramError(f"Telegram answered HTTP {response.status_code}")
    return True
