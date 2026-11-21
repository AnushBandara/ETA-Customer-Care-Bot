"""Page access tokens, encrypted at rest with Fernet (design §26.2).

The key (PAGE_TOKEN_KEY) is a secret file, never in the database, a backup, or git. Only the
Graph client decrypts. The dashboard never shows a saved token.
"""

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings


class TokenKeyError(RuntimeError):
    """PAGE_TOKEN_KEY is missing, malformed, or not the key the token was saved with."""


def _fernet() -> Fernet:
    key = get_settings().page_token_key
    if key is None or not key.get_secret_value():
        raise TokenKeyError("PAGE_TOKEN_KEY is not set")
    try:
        return Fernet(key.get_secret_value())
    except ValueError as exc:
        raise TokenKeyError("PAGE_TOKEN_KEY is not a valid Fernet key") from exc


def encrypt(token: str) -> bytes:
    return _fernet().encrypt(token.encode())


def decrypt(blob: bytes) -> str:
    try:
        return _fernet().decrypt(bytes(blob)).decode()
    except InvalidToken as exc:
        raise TokenKeyError("the Page token cannot be read with this PAGE_TOKEN_KEY") from exc
