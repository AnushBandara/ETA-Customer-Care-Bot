"""Remove personal details before text leaves the machine (design §10.3, RPL-03, NAME-02).

The model sees `<NAME>`, `<PHONE>`, `<EMAIL>`, `<URL>`, and `<NUMBER>` instead.
"""

import re

from app.routing.normalize import ZERO_WIDTH

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
URL = re.compile(
    r"\S+://\S+|www\.\S+"
    # A host without a scheme, such as bit.ly/x. Emails are already gone.
    r"|(?<![\w@.-])(?:[a-z0-9-]+\.)+[a-z]{2,}\b(?![@\w-]|\.\w)\S*",
    re.IGNORECASE,
)
# Sri Lankan mobiles, then any long dialable number.
PHONE = re.compile(r"(?<!\d)(?:(?:\+?94|0)[\s-]?7\d(?:[\s-]?\d){7}|\+?\d[\d\s-]{8,}\d)(?!\d)")
NUMBER = re.compile(r"\d{6,}")  # account, card, or OTP numbers
# Word edges that also work for Sinhala, whose vowel signs are not \w.
EDGE = r"\w" + chr(0x0D80) + "-" + chr(0x0DFF)


def redact(text: str, first_name: str | None = None, last_name: str | None = None) -> str:
    t = text.translate(ZERO_WIDTH)  # so a hidden character cannot split a name or number
    t = EMAIL.sub("<EMAIL>", t)
    t = URL.sub("<URL>", t)
    t = PHONE.sub("<PHONE>", t)
    t = NUMBER.sub("<NUMBER>", t)
    for token in _name_tokens(first_name, last_name):
        pattern = rf"(?<![{EDGE}]){re.escape(token)}(?![{EDGE}])"
        t = re.sub(pattern, "<NAME>", t, flags=re.IGNORECASE)
    return t


def _name_tokens(*names: str | None) -> list[str]:
    tokens = {
        tok
        for name in names
        if name
        for tok in name.translate(ZERO_WIDTH).split()
        if len(tok.strip(".-'")) >= 2  # an initial such as "J." would hit too much text
    }
    return sorted(tokens, key=len, reverse=True)
