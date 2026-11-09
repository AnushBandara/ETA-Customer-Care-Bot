"""Remove personal details before text leaves the machine (design §10.3, RPL-03, NAME-02).

The model sees `<NAME>`, `<PHONE>`, `<EMAIL>`, `<URL>`, and `<NUMBER>` instead. Patterns
are kept narrow enough that ordinary chat ("ok.thanks", "rs 500 1000") stays readable.
"""

import re
import unicodedata

from app.routing.normalize import ZERO_WIDTH

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Hosts written without a scheme are links only with a common top-level domain or a path,
# so "ok.thanks" is not one.
TLDS = "com|lk|net|org|io|ly|me|co|info|app|xyz|link|site|online|gl|gg|to|tv|uk|in"
URL = re.compile(
    r"\b[a-z][a-z0-9+.\-]*://\S+|www\.\S+"
    rf"|(?<![\w@.-])(?:[a-z0-9-]+\.)+(?:(?:{TLDS})\b(?!\.\w)|[a-z]{{2,}}/)\S*",
    re.IGNORECASE,
)
URL_END = ".,;:!?)]}'\""  # sentence punctuation after a link stays in the text
# Sri Lankan numbers (mobile and landline, local or +94), and international numbers that
# start with +. Separators are single spaces or hyphens, never newlines.
PHONE = re.compile(
    r"(?<![\d+])(?:(?:\+94|94|0)[ -]?\d{2}(?:[ -]?\d){7}|\+\d{1,3}(?:[ -]?\d){6,12})(?!\d)"
)
NUMBER = re.compile(r"\d{6,}")  # account, card, or OTP numbers
# Word edges that also work for Sinhala (its vowel signs are not \w), and keep names from
# matching inside a placeholder such as <PHONE>.
EDGE = r"\w<>" + chr(0x0D80) + "-" + chr(0x0DFF)


def redact(text: str, first_name: str | None = None, last_name: str | None = None) -> str:
    # NFC and no zero-width characters, so a name or number cannot hide behind another
    # encoding of the same letters.
    t = _clean(text)
    t = EMAIL.sub("<EMAIL>", t)
    t = URL.sub(_url, t)
    t = PHONE.sub("<PHONE>", t)
    t = NUMBER.sub("<NUMBER>", t)
    for token in _name_tokens(first_name, last_name):
        pattern = rf"(?<![{EDGE}]){re.escape(token)}(?![{EDGE}])"
        t = re.sub(pattern, "<NAME>", t, flags=re.IGNORECASE)
    return t


def _url(found: re.Match) -> str:
    url = found.group()
    return "<URL>" + url[len(url.rstrip(URL_END)) :]


def _clean(text: str) -> str:
    return unicodedata.normalize("NFC", text).translate(ZERO_WIDTH)


def _name_tokens(*names: str | None) -> list[str]:
    tokens = {
        tok
        for name in names
        if name
        for tok in _clean(name).split()
        if len(tok.strip(".-'")) >= 2  # an initial such as "J." would hit too much text
    }
    return sorted(tokens, key=len, reverse=True)
