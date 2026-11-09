"""X-Hub-Signature-256 check for Meta webhooks (design §7.1, MSG-01)."""

import hashlib
import hmac

PREFIX = "sha256="


def verify(raw: bytes, header: str | None, secret: str) -> bool:
    """True if the header is the HMAC-SHA256 of the raw body with the app secret."""
    if not secret or not header or not header.startswith(PREFIX):
        return False
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest().encode()
    # Bytes, so a non-ASCII header compares as unequal instead of raising.
    return hmac.compare_digest(header[len(PREFIX) :].encode(), expected)
