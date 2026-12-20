"""Turn a Bot API response or exception into an outcome (design §32.6).

Returns the same Outcome kinds as app.meta.errors, so the send handler treats both channels
alike. Only Telegram's numeric error_code and a short reason are kept, never the description.
"""

import httpx

from app.meta.errors import AUTH, OK, PERMANENT, PERMISSION, RETRYABLE, UNCERTAIN, Outcome
from app.meta.errors import _exception as classify_exception

FILE_REFUSED = "file_refused"
# Words in a 400 description that mean the account's connection, not this chat (S28.1 saw
# BUSINESS_CONNECTION_INVALID after a disconnect).
CONNECTION_WORDS = ("business_connection", "business connection", "not enough rights")
FILE_WORDS = ("wrong file identifier", "wrong remote file", "file_id")


def classify(result: httpx.Response | Exception) -> Outcome:
    if isinstance(result, Exception):
        return classify_exception(result)
    try:
        body = result.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        body = {}
    if result.is_success and body.get("ok") is True:
        return Outcome(OK, "ok")
    code = _int(body.get("error_code")) or result.status_code
    if code == 429:
        parameters = body.get("parameters")
        wait = _int(parameters.get("retry_after")) if isinstance(parameters, dict) else None
        return Outcome(RETRYABLE, "rate_limit", code, retry_after=wait)
    if code >= 500 or result.is_success:
        return Outcome(UNCERTAIN, f"http_{code}", code)
    if code == 401:
        return Outcome(AUTH, "token_invalid", code)
    description = str(body.get("description") or "").lower()
    if code == 403 or any(word in description for word in CONNECTION_WORDS):
        return Outcome(PERMISSION, "business_connection", code)
    if any(word in description for word in FILE_WORDS):
        return Outcome(PERMANENT, FILE_REFUSED, code)
    return Outcome(PERMANENT, f"http_{code}", code)


def _int(value: object) -> int | None:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
