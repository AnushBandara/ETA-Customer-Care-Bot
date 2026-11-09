"""Language detection and resolution (design §9.4, plan S7.4 and S7.7, LANG-01 to LANG-03).

The cases are written from patterns in the Page export: frequent Singlish tokens and
shorthand, Sinhala script with English product words, and short English questions. No real
names or messages are used.
"""

from types import SimpleNamespace

import pytest

from app.routing import language as lang
from app.routing.language import Detection, detect, english_words, resolve, singlish_words

ZWSP = chr(0x200B)

CASES = [
    # Sinhala script, including English product words inside (LANG-01)
    ("කොහොමද", "si"),
    ("ලින්ක් එක එවන්න", "si"),
    ("app එක download කරන්නෙ කොහොමද", "si"),
    ("මට link එක එවන්න", "si"),
    ("account එක හදන්නෙ කොහොමද?", "si"),
    (f"ලින්{ZWSP}ක් එක දෙන්න", "si"),  # zero-width space inside a word
    ("video එක බලන්න බෑ", "si"),
    ("මම register වෙලා නෑ", "si"),
    ("හරි, මට තේරුනා", "si"),
    ("ok මම බලන්නම්", "si"),
    ("game එක ගහන්නෙ කොහොමද", "si"),
    ("සල්ලි දාන්නෙ කොහොමද", "si"),
    ("whatsapp number එක දෙන්න", "si"),  # product word ignored, vowel signs counted
    ("registration download එක", "si"),
    # Singlish, full spelling and shorthand
    ("link eka ewanna", "si-Latn"),
    ("app eka download karanne kohomada", "si-Latn"),
    ("oya kohomada", "si-Latn"),
    ("mata salli ganna one", "si-Latn"),
    ("registration karanna puluwanda", "si-Latn"),
    ("eka dnnd", "si-Latn"),
    ("link ek dnnko", "si-Latn"),
    ("acc eka hadanne kohomada", "si-Latn"),
    ("mt link eka ewnnko", "si-Latn"),
    ("krgnn bane", "si-Latn"),
    ("video eka balanna puluwanda", "si-Latn"),
    ("mama register wela nane", "si-Latn"),
    ("salli dagena gahanna", "si-Latn"),
    ("kohomada dannne", "si-Latn"),  # one known token is enough when it is a large share
    ("thynwda", "si-Latn"),
    ("plwnd", "si-Latn"),
    ("app eka", "si-Latn"),  # the product word counts for neither language
    ("Link Eka Ewanna!!!", "si-Latn"),
    ("link eka ewanna 😀", "si-Latn"),
    ("hi oya", "si-Latn"),
    ("na", "si-Latn"),  # Singlish "no"
    ("eka hari", "si-Latn"),  # a Singlish word with an affirmation is not a bare affirmation
    ("download karanna link eka dennako", "si-Latn"),
    ("https://example.com eka wada na", "si-Latn"),
    # English
    ("How do I download the app?", "en"),
    ("Can you send me the link please", "en"),
    ("thank you", "en"),
    ("hello there", "en"),
    ("i want to withdraw my money", "en"),
    ("How can I create an account", "en"),
    ("The video is not working", "en"),
    ("ok thanks", "en"),  # "thanks" makes it more than a bare affirmation
    ("Where is the registration page", "en"),
    ("I already registered", "en"),
    ("WHAT IS THIS", "en"),
    # Unknown: not enough evidence
    ("link", "unknown"),
    ("app link video", "unknown"),
    ("plz send link", "unknown"),
    ("😀", "unknown"),
    ("😀🎉🎉", "unknown"),
    ("123456", "unknown"),
    ("https://example.com", "unknown"),
    ("", "unknown"),
    ("   ", "unknown"),
    ("?!", "unknown"),
    ("xyzzy qwrtp", "unknown"),
    ("hmm", "unknown"),
    ("hi", "unknown"),  # one English word is too little to switch language (LANG-02)
    ("hello", "unknown"),
    ("no", "unknown"),
    ("ok 123", "unknown"),
    # Affirmations: unknown language, flagged
    ("ok", "unknown"),
    ("hari", "unknown"),
    ("ow", "unknown"),
    ("හරි", "unknown"),
    ("👍", "unknown"),
]

AFFIRMATIONS = [
    "ok",
    "OK!",
    "okay",
    "k",
    "hari",
    "harii",
    "hri",
    "hrii",
    "ow",
    "ou",
    "yes",
    "ha",
    "හරි",
    "ඔව්",
    "👍",
    "👍🏽",
    "👌",
    "ok 👍",
    "ow hari",
    "hari hari",
    "Ok.",
]


def test_at_least_60_cases():
    assert len(CASES) >= 60


@pytest.mark.parametrize(("text", "expected"), CASES)
def test_detect_language(text, expected):
    assert detect(text).language == expected


@pytest.mark.parametrize(("text", "expected"), CASES)
def test_only_real_languages_are_confident(text, expected):
    assert detect(text).confident is (expected != "unknown")


@pytest.mark.parametrize("text", AFFIRMATIONS)
def test_affirmations(text):
    assert detect(text) == Detection("unknown", False, True, "affirmation")


@pytest.mark.parametrize(
    "text", ["ok thanks", "eka hari", "ok 😀", "hari, link eka", "", "😀", "okay then", "no"]
)
def test_not_bare_affirmations(text):
    assert detect(text).affirmation is False


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("😀", "no_letters"),
        ("123", "no_letters"),
        ("link", "product_terms_only"),
        ("කොහොමද", "sinhala_script"),
        ("oya kohomada", "singlish"),
        ("thank you", "english"),
        ("plz send link", "unclear"),
        ("ok", "affirmation"),
    ],
)
def test_reasons(text, reason):
    assert detect(text).reason == reason


def test_sinhala_share_threshold():
    # 3 Sinhala letters of 10 is exactly 30%: Sinhala.
    assert detect("කමට abcdefg").language == "si"
    assert detect("ක abcdefghijk").language != "si"


def test_english_needs_no_singlish_and_a_large_share():
    # One Singlish word of five: not Singlish (under 30%), and not English (a Singlish word).
    assert detect("send me the thing eka").language == "unknown"
    assert detect("send me the thing eka ewanna").language == "si-Latn"  # two Singlish words
    assert detect("send xyzzy qwrtp").language == "unknown"  # only 1 of 3 tokens is English


def test_word_lists_are_loaded_and_disjoint():
    singlish, english = singlish_words(), english_words()
    assert len(singlish) >= 400 and len(english) >= 4500
    assert not singlish & english
    for token in ("eka", "oya", "mama", "kohomada", "dnnd", "hari", "da", "ne"):
        assert token in singlish
    assert "the" in english and "eka" not in english
    assert not lang.PRODUCT_TERMS & singlish


# --- resolution ----------------------------------------------------------------------------


def conversation(language=None, reason=None):
    return SimpleNamespace(language=language, language_reason=reason)


@pytest.mark.parametrize(
    ("text", "conv", "expected"),
    [
        # A clear turn wins and is remembered when it differs (LANG-02).
        ("oya kohomada", conversation("en", "detected"), ("si-Latn", "detected", True)),
        ("oya kohomada", conversation("si-Latn", "detected"), ("si-Latn", "detected", False)),
        ("How do I register", conversation(), ("en", "detected", True)),
        # A clear request in another language replaces a menu choice (LANG-03).
        ("කොහොමද", conversation("en", "menu"), ("si", "detected", True)),
        # Unknown text and affirmations reuse the menu choice, then the last clear language.
        ("ok", conversation("si", "menu"), ("si", "menu", False)),
        ("👍", conversation("si-Latn", "detected"), ("si-Latn", "context", False)),
        ("😀", conversation("en", "context"), ("en", "context", False)),
        ("hi", conversation("si", "menu"), ("si", "menu", False)),
        # Nothing to go on: no language (the caller hands off if a reply depends on it).
        ("hari", conversation(), (None, "unclear", False)),
        ("link", conversation(), (None, "unclear", False)),
    ],
)
def test_resolve(text, conv, expected):
    resolution = resolve(detect(text), conv)
    assert (resolution.language, resolution.reason, resolution.remember) == expected
