"""Point the customer bot at the webhook and check it (design §32.3).

Usage:
  python -m app.tools.telegram set-webhook --url https://<hook host>/webhooks/telegram
  python -m app.tools.telegram info

Run set-webhook at install and after a hostname or secret change. Nothing printed holds the
bot token or the secret.
"""

import argparse
import sys
from urllib.parse import urlsplit

import httpx

from app.config import get_settings
from app.telegram.client import _http
from app.webhook.main import TELEGRAM_PATH

ALLOWED_UPDATES = [
    "business_connection",
    "business_message",
    "edited_business_message",
    "deleted_business_messages",
    "callback_query",
]
MAX_CONNECTIONS = 10


def set_webhook(url: str) -> str:
    """Returns a line to print. Raises ValueError on a bad URL or a refusal."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.path != TELEGRAM_PATH:
        raise ValueError(f"the URL must be https://<hook host>{TELEGRAM_PATH}")
    secret = get_settings().telegram_webhook_secret.get_secret_value()  # type: ignore[union-attr]
    body = {
        "url": url,
        "secret_token": secret,
        "allowed_updates": ALLOWED_UPDATES,
        "max_connections": MAX_CONNECTIONS,
    }
    _ok(_http().post("/setWebhook", json=body))
    return f"Telegram now sends the customer bot's updates to {url}"


def info() -> str:
    found = _ok(_http().post("/getWebhookInfo", json={}))
    lines = [
        f"url: {found.get('url') or '(none)'}",
        f"waiting updates: {found.get('pending_update_count', 0)}",
        f"updates: {', '.join(found.get('allowed_updates') or ['(Telegram default)'])}",
    ]
    if found.get("last_error_date"):
        lines.append(f"last error: {found.get('last_error_message')} ({found['last_error_date']})")
    return "\n".join(lines)


def _ok(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict) or body.get("ok") is not True:
        code = body.get("error_code") if isinstance(body, dict) else None
        raise ValueError(f"Telegram refused the call (HTTP {response.status_code}, code {code})")
    result = body.get("result")
    return result if isinstance(result, dict) else {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tools.telegram")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("set-webhook").add_argument("--url", required=True)
    commands.add_parser("info")
    args = parser.parse_args(argv)
    if not get_settings().telegram_customer_on:
        print("The customer bot token or the webhook secret is not set.", file=sys.stderr)
        return 1
    try:
        print(set_webhook(args.url) if args.command == "set-webhook" else info())
    except ValueError as exc:
        print(f"telegram {args.command} failed: {exc}", file=sys.stderr)
        return 1
    except httpx.HTTPError as exc:  # its text holds the URL, and so the token: name it only
        print(f"telegram {args.command} failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
