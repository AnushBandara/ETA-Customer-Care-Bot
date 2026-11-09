"""Which profile first names may go into a message (design §11.3, NAME-02)."""

import unicodedata

ALLOWED_PUNCT = {" ", "-", "'", "."}
MAX_NAME = 30


def usable_first_name(raw: str | None) -> str | None:
    """The name as stored (no transliteration), or None if it must not be used."""
    if not raw:
        return None
    name = " ".join(raw.split())
    if not (1 <= len(name) <= MAX_NAME):
        return None
    for ch in name:
        cat = unicodedata.category(ch)
        if not (cat.startswith("L") or cat in ("Mn", "Mc") or ch in ALLOWED_PUNCT):
            return None
    return name
