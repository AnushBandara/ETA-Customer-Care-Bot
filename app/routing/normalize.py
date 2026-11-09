"""Text normalization for triggers, sensitive terms, and affirmations (design §9.2).

Applied the same way to stored phrases and to incoming text.
"""

import unicodedata

# The export has U+200B inside Sinhala words, so exact matching must drop these.
ZERO_WIDTH = dict.fromkeys((0x200B, 0x200C, 0x200D, 0xFEFF))  # ZWSP, ZWNJ, ZWJ, BOM
# Emoji presentation selectors and the keycap mark: invisible leftovers of emoji.
EMOJI_MARKS = frozenset(map(chr, (0xFE0E, 0xFE0F, 0x20E3)))  # VS15, VS16, keycap


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFC", text).translate(ZERO_WIDTH).casefold()
    # Punctuation (P*, including Sinhala punctuation) and symbols (S*, including emoji and
    # skin tones) become spaces. Letters, digits, and Sinhala vowel signs (Mn, Mc) stay.
    t = "".join(" " if ch in EMOJI_MARKS or unicodedata.category(ch)[0] in "PS" else ch for ch in t)
    return " ".join(t.split())
