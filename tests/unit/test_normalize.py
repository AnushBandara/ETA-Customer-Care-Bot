"""Text normalization (design §9.2, plan S7.1, pulled into S6 for trigger phrases)."""

import unicodedata

import pytest

from app.routing.normalize import normalize

ZWSP, ZWJ, BOM, VS16, KEYCAP = map(chr, (0x200B, 0x200D, 0xFEFF, 0xFE0F, 0x20E3))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (f"ලින්{ZWSP}ක් එක", "ලින්ක් එක"),  # U+200B inside a Sinhala word
        (f"{BOM}hari", "hari"),
        (f"ශ්{ZWJ}රී", "ශ්රී"),  # ZWJ conjunct, as incoming text arrives
        ("Link eka ewanna!!!", "link eka ewanna"),
        ("HARI.", "hari"),
        ("ok?", "ok"),
        ("eka, eka; eka: eka", "eka eka eka eka"),
        ("හරි ෴", "හරි"),  # Sinhala punctuation (kunddaliya)
        ("ok 👍🏽", "ok"),  # emoji with a skin tone
        (f"ok ✅{VS16}", "ok"),
        (f"1{VS16}{KEYCAP} step", "1 step"),
        ("  many   spaces\n\there ", "many spaces here"),
        ("STRASSE straße", "strasse strasse"),  # casefold, not lower
        ("😀🎉", ""),
        ("", ""),
        ("link-eka", "link eka"),
        ("rs. 500", "rs 500"),
    ],
)
def test_normalize(raw, expected):
    assert normalize(raw) == expected


def test_nfc_and_nfd_input_match():
    word = "කෝ"  # vowel sign that has a decomposed form
    assert normalize(unicodedata.normalize("NFD", word)) == normalize(word)


def test_sinhala_vowel_signs_are_kept():
    assert normalize("කොහොමද") == "කොහොමද"


def test_idempotent():
    once = normalize(f"Hari! {ZWSP}ok 👍")
    assert normalize(once) == once
