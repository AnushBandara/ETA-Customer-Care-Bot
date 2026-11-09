"""Redaction before text leaves the machine (design §10.3, plan S7.6 and S7.7).

Names and numbers here are made up.
"""

import pytest

from app.routing.redact import redact

ZWSP = chr(0x200B)


@pytest.mark.parametrize(
    "phone",
    [
        "0771234567",
        "077 123 4567",
        "077-123-4567",
        "077 1234567",
        "+94771234567",
        "+94 77 123 4567",
        "94771234567",
        "0112345678",  # a landline, caught by the general pattern
        "+44 20 7946 0958",  # international
    ],
)
def test_phone_numbers(phone):
    assert redact(f"call {phone} now") == "call <PHONE> now"


@pytest.mark.parametrize(
    "email", ["nimal@example.com", "n.perera+app@mail.example.lk", "ABC_1@x-y.co.uk"]
)
def test_emails(email):
    assert redact(f"mail {email} ok") == "mail <EMAIL> ok"


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/a?b=1",
        "http://example.com",
        "www.example.com/x",
        "bit.ly/abc",
        "example.lk",
    ],
)
def test_urls(url):
    assert redact(f"see {url} now") == "see <URL> now"


@pytest.mark.parametrize("number", ["123456", "98765432", "4111111111111111"])
def test_long_numbers(number):
    assert redact(f"code {number}") in ("code <NUMBER>", "code <PHONE>")


@pytest.mark.parametrize("short", ["12345", "rs 500", "2.5", "10 minutes"])
def test_short_numbers_stay(short):
    assert redact(short) == short


@pytest.mark.parametrize(
    ("text", "first", "last", "expected"),
    [
        ("I am Nimal", "Nimal", None, "I am <NAME>"),
        ("i am NIMAL perera", "Nimal", "Perera", "i am <NAME> <NAME>"),
        ("මම නිමල්", "නිමල්", None, "මම <NAME>"),
        (f"මම නි{ZWSP}මල්", "නිමල්", None, "මම <NAME>"),  # a hidden character cannot hide it
        ("නිමල්ගෙ phone එක", "නිමල්", None, "නිමල්ගෙ phone එක"),  # only whole words
        ("Nimalka is here", "Nimal", None, "Nimalka is here"),
        ("Anne-Marie said", "Anne-Marie", None, "<NAME> said"),
        ("J. R. here", "J. R.", None, "J. R. here"),  # initials are too short to match safely
        ("no name", None, None, "no name"),
        ("Mary Ann and Ann", "Mary Ann", None, "<NAME> <NAME> and <NAME>"),
    ],
)
def test_names(text, first, last, expected):
    assert redact(text, first, last) == expected


def test_everything_together():
    text = (
        "I am Nimal, call 0771234567 or mail nimal@example.com, "
        "link https://x.example/a, otp 123456"
    )
    assert redact(text, "Nimal") == (
        "I am <NAME>, call <PHONE> or mail <EMAIL>, link <URL> otp <NUMBER>"
    )


def test_plain_text_is_unchanged():
    text = "link eka ewanna, mata app eka download karanna ona"
    assert redact(text, "Nimal") == text
