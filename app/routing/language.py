"""Language of a customer turn, and the language to reply in (design §9.4, LANG-01, LANG-02).

Thresholds are module constants, covered by tests/unit/test_language.py. Tune them on the
evaluation set (design §20), never by hand in production.
"""

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from app.routing.normalize import ZERO_WIDTH, normalize
from app.routing.redact import URL

DATA = Path(__file__).parent / "data"

SINHALA_BLOCK = range(0x0D80, 0x0E00)
SINHALA_MIN_SHARE = 0.3  # of Sinhala and Latin letters outside product words, for si
SINGLISH_MIN_TOKENS = 2  # or SINGLISH_MIN_SHARE of the counted tokens, for si-Latn
SINGLISH_MIN_SHARE = 0.3
ENGLISH_MIN_SHARE = 0.6  # with no Singlish token, for en
ENGLISH_MIN_TOKENS = 2  # one word such as "hi" or "no" is too little to switch language

# English product words appear in every language, so they count for neither (LANG-01).
PRODUCT_TERMS = frozenset(
    "app apk link account video register registration game download install login password "
    "messenger whatsapp facebook".split()
)
AFFIRMATION_WORDS = frozenset(
    "ok okay okey oky okk k kk hari harii hariii hri hrii haree hare hree ow ou ov oww owww "
    "yes ya yeah yep ha haa හරි හරී ඔව් ඔව හා".split()
)
AFFIRMATION_EMOJI = frozenset("👍👌✅🆗")

LATIN_RE = re.compile(r"[a-z]+")

# Alphabets an added language can be recognized by (design §26.5): ISO 15924 code -> the
# first word of its letters' Unicode names. Sinhala is built in.
SCRIPTS = {
    "Arab": "ARABIC", "Armn": "ARMENIAN", "Beng": "BENGALI", "Cyrl": "CYRILLIC",
    "Deva": "DEVANAGARI", "Ethi": "ETHIOPIC", "Geor": "GEORGIAN", "Grek": "GREEK",
    "Gujr": "GUJARATI", "Guru": "GURMUKHI", "Hang": "HANGUL", "Hani": "CJK", "Hebr": "HEBREW",
    "Khmr": "KHMER", "Knda": "KANNADA", "Laoo": "LAO", "Mlym": "MALAYALAM", "Mymr": "MYANMAR",
    "Sinh": "SINHALA", "Taml": "TAMIL", "Telu": "TELUGU", "Thai": "THAI", "Tibt": "TIBETAN",
}  # fmt: skip
SCRIPT_MIN_SHARE = SINHALA_MIN_SHARE  # of all letters, the same rule as Sinhala


@dataclass(frozen=True)
class Detection:
    language: str  # si, si-Latn, en, or unknown
    confident: bool
    affirmation: bool
    reason: str


@dataclass(frozen=True)
class Resolution:
    language: str | None  # None: no reliable language; hand off if a reply depends on it
    reason: str  # detected, menu, context, or unclear
    remember: bool  # store as the conversation's language (a clear turn that differs)


def detect(text: str, scripts: Mapping[str, str] | None = None) -> Detection:
    """The language of one turn. `scripts` maps added languages to their alphabet (code ->
    ISO 15924 script); the built-in detector handles si, si-Latn, and en (design §26.5)."""
    if is_affirmation(text):
        return Detection("unknown", False, True, "affirmation")
    t = normalize(URL.sub(" ", text))
    if not any(ch.isalpha() for ch in t):
        return Detection("unknown", False, False, "no_letters")  # emoji, digits, or links only
    if scripts and (found := _by_script(t, scripts)) is not None:
        return Detection(found, True, False, "script")
    # Product words count for neither language (LANG-01). Sinhala vowel signs count as
    # Sinhala, so a short Sinhala sentence is not outweighed by one English word.
    tokens = [tok for tok in LATIN_RE.findall(t) if tok not in PRODUCT_TERMS]
    sinhala = sum(ord(ch) in SINHALA_BLOCK for ch in t)
    latin = sum(map(len, tokens))
    if sinhala + latin == 0:
        return Detection("unknown", False, False, "product_terms_only")
    if sinhala / (sinhala + latin) >= SINHALA_MIN_SHARE:
        return Detection("si", True, False, "sinhala_script")
    singlish = sum(tok in singlish_words() for tok in tokens)
    english = sum(tok in english_words() for tok in tokens)
    if singlish >= SINGLISH_MIN_TOKENS or singlish / len(tokens) >= SINGLISH_MIN_SHARE:
        return Detection("si-Latn", True, False, "singlish")
    if (
        singlish == 0
        and english >= ENGLISH_MIN_TOKENS
        and english / len(tokens) >= ENGLISH_MIN_SHARE
    ):
        return Detection("en", True, False, "english")
    return Detection("unknown", False, False, "unclear")


def _by_script(text: str, scripts: Mapping[str, str]) -> str | None:
    """The added language whose alphabet has at least SCRIPT_MIN_SHARE of the letters."""
    letters = [ch for ch in text if ch.isalpha()]
    for code, script in scripts.items():
        prefix = SCRIPTS.get(script, "\0") + " "
        count = sum(unicodedata.name(ch, "").startswith(prefix) for ch in letters)
        if count and count / len(letters) >= SCRIPT_MIN_SHARE:
            return code
    return None


def resolve(detection: Detection, conversation: Any) -> Resolution:
    """The reply language for a turn. `conversation` has `language` and `language_reason`.

    A clear turn wins and is remembered. Otherwise a menu choice, then the last clear
    language, is reused; reusing a language alone never authorizes a reply (LANG-02).
    """
    current = conversation.language
    if detection.confident:
        return Resolution(detection.language, "detected", detection.language != current)
    if current is None:
        return Resolution(None, "unclear", False)
    reason = "menu" if conversation.language_reason == "menu" else "context"
    return Resolution(current, reason, False)


def is_affirmation(text: str) -> bool:
    """A bare "ok", "hari", "ow", 👍, or a few of them, with nothing else (design §9.4 step 6)."""
    words = normalize(text).split()
    emoji = {ch for ch in text.translate(ZERO_WIDTH) if unicodedata.category(ch) == "So"}
    if not words and not emoji:
        return False
    return all(w in AFFIRMATION_WORDS for w in words) and emoji <= AFFIRMATION_EMOJI


@cache
def singlish_words() -> frozenset[str]:
    return _words("singlish.txt")


@cache
def english_words() -> frozenset[str]:
    return _words("english.txt")


def _words(name: str) -> frozenset[str]:
    lines = (DATA / name).read_text(encoding="utf-8").splitlines()
    return frozenset(w.strip() for w in lines if w.strip() and not w.startswith("#"))
