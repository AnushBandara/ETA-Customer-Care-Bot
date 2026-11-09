"""Which profile first names may go into a message (design §11.3, NAME-02)."""

import unicodedata

ALLOWED_PUNCT = {" ", "-", "'", "."}
# Sinhala writes some conjuncts with ZWJ (and rarely ZWNJ), so they are part of a name.
JOINERS = {chr(0x200C), chr(0x200D)}
# Invisible characters with no meaning in a name: zero-width space and BOM.
INVISIBLE = dict.fromkeys((0x200B, 0xFEFF))
MAX_NAME = 30


def usable_first_name(raw: str | None) -> str | None:
    """The name as stored (no transliteration), or None if it must not be used."""
    if not raw:
        return None
    name = " ".join(raw.translate(INVISIBLE).split())
    if not (1 <= len(name) <= MAX_NAME):
        return None
    for ch in name:
        cat = unicodedata.category(ch)
        if not (cat.startswith("L") or cat in ("Mn", "Mc") or ch in ALLOWED_PUNCT | JOINERS):
            return None
    if not any(unicodedata.category(ch).startswith("L") for ch in name):
        return None  # punctuation only, such as "-" or "."
    return name
