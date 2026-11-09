"""Language of a customer turn, and the language to reply in (design §9.4, LANG-01, LANG-02).

Thresholds are module constants, covered by tests/unit/test_language.py. Tune them on the
evaluation set (design §20), never by hand in production.
"""

import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from app.routing.normalize import ZERO_WIDTH, normalize

DATA = Path(__file__).parent / "data"

SINHALA_BLOCK = range(0x0D80, 0x0E00)
SINHALA_MIN_SHARE = 0.3  # of letters, for si
SINGLISH_MIN_TOKENS = 2  # or SINGLISH_MIN_SHARE of the counted tokens, for si-Latn
SINGLISH_MIN_SHARE = 0.3
ENGLISH_MIN_SHARE = 0.6  # with no Singlish token, for en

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

URL_RE = re.compile(r"\S+://\S+|www\.\S+", re.IGNORECASE)
LATIN_RE = re.compile(r"[a-z]+")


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


def detect(text: str) -> Detection:
    if is_affirmation(text):
        return Detection("unknown", False, True, "affirmation")
    t = normalize(URL_RE.sub(" ", text))
    letters = [ch for ch in t if ch.isalpha()]
    if not letters:
        return Detection("unknown", False, False, "no_letters")  # emoji, digits, or links only
    sinhala = sum(ord(ch) in SINHALA_BLOCK for ch in letters)
    if sinhala / len(letters) >= SINHALA_MIN_SHARE:
        return Detection("si", True, False, "sinhala_script")
    tokens = [tok for tok in LATIN_RE.findall(t) if tok not in PRODUCT_TERMS]
    if not tokens:
        return Detection("unknown", False, False, "product_terms_only")
    singlish = sum(tok in singlish_words() for tok in tokens)
    english = sum(tok in english_words() for tok in tokens)
    if singlish >= SINGLISH_MIN_TOKENS or singlish / len(tokens) >= SINGLISH_MIN_SHARE:
        return Detection("si-Latn", True, False, "singlish")
    if singlish == 0 and english / len(tokens) >= ENGLISH_MIN_SHARE:
        return Detection("en", True, False, "english")
    return Detection("unknown", False, False, "unclear")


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
