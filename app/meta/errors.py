"""Turn a Graph response or exception into an outcome (design §12.4, REL-01).

The key question for a send is whether Meta could have delivered it. Only a definite
rejection may be retried; anything that may have gone out is `uncertain` and is never
resent automatically.
"""

from dataclasses import dataclass

import httpx

OK, RETRYABLE, PERMANENT, AUTH, PERMISSION, UNCERTAIN = (
    "ok",
    "retryable",
    "permanent",
    "auth",
    "permission",
    "uncertain",
)
RATE_LIMIT_CODES = frozenset({4, 17, 32, 613})
TEMPORARY_CODE = 1200
OUTSIDE_WINDOW = (10, 2018278)
# The label API until a Page admin accepts the contact-label terms (seen in B3).
LABEL_TERMS = (2, 2018344)
UNAVAILABLE_CODE = 551
TOKEN_CODE = 190


@dataclass(frozen=True)
class Outcome:
    kind: str  # ok, retryable, permanent, auth, permission, uncertain
    reason: str  # a short code for logs and error_code; never Meta's message text
    code: int | None = None
    subcode: int | None = None
    retry_after: int | None = None  # Telegram's wait for a 429, in seconds


def classify(result: httpx.Response | Exception) -> Outcome:
    if isinstance(result, Exception):
        return _exception(result)
    if result.is_success:
        return Outcome(OK, "ok")
    code, subcode = _error_codes(result)
    # A throttle or temporary failure is a definite rejection, even with a 5xx status.
    if code in RATE_LIMIT_CODES:
        return Outcome(RETRYABLE, "rate_limit", code, subcode)
    if code == TEMPORARY_CODE:
        return Outcome(RETRYABLE, "temporary", code, subcode)
    if result.status_code >= 500:
        return Outcome(UNCERTAIN, f"http_{result.status_code}", code, subcode)
    if (code, subcode) == OUTSIDE_WINDOW:
        return Outcome(PERMANENT, "outside_window", code, subcode)
    if (code, subcode) == LABEL_TERMS:
        return Outcome(PERMISSION, "label_terms_not_accepted", code, subcode)
    if code == UNAVAILABLE_CODE:
        return Outcome(PERMANENT, "recipient_unavailable", code, subcode)
    if code == TOKEN_CODE:
        return Outcome(AUTH, "token_invalid", code, subcode)
    if code == 10 and subcode is not None:
        # A policy subcode concerns this recipient, not the Page: no global pause.
        return Outcome(PERMANENT, f"policy_{subcode}", code, subcode)
    if code == 10 or (code is not None and 200 <= code <= 299):
        return Outcome(PERMISSION, "permission", code, subcode)
    return Outcome(PERMANENT, f"http_{result.status_code}", code, subcode)


def _exception(exc: Exception) -> Outcome:
    # Connecting failed, so nothing was sent: safe to retry.
    if isinstance(exc, httpx.ConnectError | httpx.ConnectTimeout | httpx.PoolTimeout):
        return Outcome(RETRYABLE, "connect")
    # The request may have reached Meta: a read timeout, a reset, a broken response.
    return Outcome(UNCERTAIN, type(exc).__name__)


def _error_codes(response: httpx.Response) -> tuple[int | None, int | None]:
    try:
        error = response.json().get("error") or {}
        code, subcode = error.get("code"), error.get("error_subcode")
    except (ValueError, AttributeError):
        return None, None
    return _int(code), _int(subcode)


def _int(value: object) -> int | None:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
