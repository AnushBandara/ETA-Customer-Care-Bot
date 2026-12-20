"""Names, rendering, and editor validation (design §11.1, §11.3, plan S6.6).

The database side (versions, lookups, import) is in tests/integration/test_messages.py.
"""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.messages.names import usable_first_name
from app.messages.render import NoVariant, render
from app.messages.validate import Catalog, Trigger, links, validate_version

# --- names -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("නිමල්", "නිමල්"),  # Sinhala script with vowel signs and virama
        ("Nimal", "Nimal"),
        ("  Nimal  ", "Nimal"),
        ("Anne-Marie", "Anne-Marie"),
        ("O'Neil", "O'Neil"),
        ("J. R.", "J. R."),
        ("Mary   Ann", "Mary Ann"),
        ("A" * 30, "A" * 30),
        ("A" * 31, None),  # 31 characters
        ("Nimal 😀", None),  # emoji
        ("😀", None),
        ("Nimal1", None),  # digits
        ("12345", None),
        ("Nimal!", None),
        ("www.x.com", "www.x.com"),  # letters and periods only: allowed by NAME-02
        ("x/y", None),
        ("-", None),  # punctuation only
        (". '", None),
        ("ශ්" + chr(0x200D) + "රීමාලි", "ශ්" + chr(0x200D) + "රීමාලි"),  # ZWJ conjunct kept
        ("නි" + chr(0x200B) + "මල්", "නිමල්"),  # zero-width space dropped
        (chr(0xFEFF) + "Nimal", "Nimal"),
        ("Nimal" + chr(0x200E), None),  # other format characters are not allowed
        ("", None),
        ("   ", None),
        (None, None),
    ],
)
def test_usable_first_name(raw, expected):
    assert usable_first_name(raw) == expected


# --- render ------------------------------------------------------------------------------


def version(variants=None, buttons=None):
    return SimpleNamespace(
        variants=variants
        or {
            "si": {"text": "හරි {first_name}, මෙන්න link එක", "text_no_name": "හරි, මෙන්න link එක"},
            "si-Latn": {"text": "Hari {first_name}, link eka", "text_no_name": "Hari, link eka"},
            "en": {"text": "Here is the link"},
        },
        buttons=buttons
        if buttons is not None
        else [
            {"button_id": "STEPS", "labels": {"si": "පියවර", "si-Latn": "Steps eka", "en": "Steps"}},
            {"button_id": "VIDEO", "labels": {"si": "වීඩියෝ", "si-Latn": "Video", "en": "Video"}},
        ],
    )


@pytest.mark.parametrize(
    ("language", "name", "text", "used"),
    [
        ("si", "නිමල්", "හරි නිමල්, මෙන්න link එක", True),  # inserted as stored
        ("si", "Nimal", "හරි Nimal, මෙන්න link එක", True),  # Latin name, no transliteration
        ("si-Latn", "නිමල්", "Hari නිමල්, link eka", True),
        ("si-Latn", "Nimal 😀", "Hari, link eka", False),
        ("si-Latn", "Nimal1", "Hari, link eka", False),
        ("si-Latn", "A" * 31, "Hari, link eka", False),
        ("si", None, "හරි, මෙන්න link එක", False),
        ("en", "Nimal", "Here is the link", False),  # no placeholder: the name is not used
    ],
)
def test_render_name(language, name, text, used):
    rendered = render(version(), language, name)
    assert (rendered.text, rendered.used_name) == (text, used)


def test_render_quick_replies_in_the_chosen_language():
    assert render(version(), "si", None).quick_replies == [
        {"content_type": "text", "title": "පියවර", "payload": "BTN:STEPS"},
        {"content_type": "text", "title": "වීඩියෝ", "payload": "BTN:VIDEO"},
    ]
    assert [q["title"] for q in render(version(), "si-Latn", None).quick_replies] == [
        "Steps eka",
        "Video",
    ]
    assert render(version(buttons=[]), "en", None).quick_replies == []


def test_render_skips_a_button_without_a_label_for_the_language():
    buttons = [{"button_id": "A", "labels": {"en": "A"}}]
    assert render(version(buttons=buttons), "si", None).quick_replies == []


@pytest.mark.parametrize("language", ["fr", "en"])
def test_render_without_variant(language):
    with pytest.raises(NoVariant):
        render(version(variants={"si": {"text": "x"}, "en": {"text": ""}}), language, None)


# --- validation --------------------------------------------------------------------------

CATALOG = Catalog(
    keys=frozenset({"SEND_LINK", "OFFER_LINK", "STEPS"}),
    triggers=(
        Trigger("link eka", "si-Latn", None, "OFFER_LINK"),
        Trigger("hari", None, "OFFER_LINK", "OFFER_LINK"),
        Trigger("own phrase", None, None, "SEND_LINK"),
    ),
    button_ids={"TAKEN": "OFFER_LINK", "MINE": "SEND_LINK"},
    link_domains=frozenset({"example.com"}),
)


def valid(**changes):
    data = {
        "description": "Send the download link when the customer asks for it.",
        "model_available": True,
        "variants": {
            "si": {"text": "හරි {first_name} https://get.example.com/app", "text_no_name": "හරි"},
            "en": {"text": "Here: https://example.com/a?b=1"},
        },
        "buttons": [
            {
                "button_id": "STEPS_BTN",
                "labels": {"si": "පියවර", "en": "Steps"},
                "target_key": "STEPS",
            }
        ],
        "triggers": [
            {"phrase": "Link eka ewanna!", "language": "si-Latn"},
            {"phrase": "ok", "after_key": "OFFER_LINK", "window_min": 30, "language": "en"},
        ],
    }
    data.update(changes)
    return data


def errors(data, key="SEND_LINK", catalog=CATALOG):
    return validate_version(data, key, catalog)


def one_error(data, contains, **kwargs):
    found = errors(data, **kwargs)
    assert len(found) == 1, found
    assert contains in found[0], found
    return found[0]


def test_valid_version():
    assert errors(valid()) == []


def test_not_a_mapping():
    assert errors(["x"]) == ["the message must be a mapping of fields"]


# Variants


@pytest.mark.parametrize("variants", [None, {}, "text", {"si": {"text": "  "}}])
def test_needs_one_variant(variants):
    assert errors(valid(variants=variants, buttons=[]))


def test_unknown_language():
    one_error(valid(variants={"fr": {"text": "x"}, "en": {"text": "x"}}, buttons=[]), "variants.fr")


def test_variant_without_text():
    one_error(
        valid(variants={"en": {"text_no_name": "x"}}, buttons=[]), "variants.en: needs a text"
    )


def test_text_length_limit():
    assert errors(valid(variants={"en": {"text": "x" * 2000}}, buttons=[])) == []
    one_error(valid(variants={"en": {"text": "x" * 2001}}, buttons=[]), "over 2,000")


def test_text_length_counts_the_longest_name():
    text = "x" * (2000 - 30) + "{first_name}"  # 1,982 characters, 2,000 with a 30-letter name
    assert errors(valid(variants={"en": {"text": text, "text_no_name": "x"}}, buttons=[])) == []
    one_error(
        valid(variants={"en": {"text": "x" + text, "text_no_name": "x"}}, buttons=[]), "over 2,000"
    )


def test_no_name_text_length_limit():
    one_error(
        valid(variants={"en": {"text": "{first_name}", "text_no_name": "x" * 2001}}, buttons=[]),
        "text_no_name: over 2,000",
    )


# Placeholders


@pytest.mark.parametrize("bad", ["{name}", "{first_name }", "{}", "{last_name}"])
def test_unknown_placeholder(bad):
    one_error(valid(variants={"en": {"text": f"Hi {bad}"}}, buttons=[]), f"placeholder {bad}")


# No-name versions


@pytest.mark.parametrize("no_name", [None, "", "  "])
def test_no_name_version_required(no_name):
    variant = {"text": "Hi {first_name}"} | ({} if no_name is None else {"text_no_name": no_name})
    one_error(valid(variants={"en": variant}, buttons=[]), "text_no_name: required")


def test_no_name_version_has_no_placeholders():
    variant = {"text": "Hi {first_name}", "text_no_name": "Hi {first_name}"}
    one_error(
        valid(variants={"en": variant}, buttons=[]), "placeholder {first_name} is not allowed"
    )


def test_empty_no_name_without_placeholder():
    one_error(valid(variants={"en": {"text": "Hi", "text_no_name": ""}}, buttons=[]), "empty")


# Links


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "https://EXAMPLE.com/x",
        "https://a.b.example.com/p?q=1",
        "www.example.com",  # written without a scheme, as in the client's templates
        "Example.COM.",
        "example.com/download",
    ],
)
def test_allowed_links(url):
    assert errors(valid(variants={"en": {"text": f"go {url} now"}}, buttons=[])) == []


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("http://example.com", "must start with https://"),
        ("ftp://example.com", "must start with https://"),
        ("https://example.com.evil.net", "not in the allowed list"),
        ("https://badexample.com", "not in the allowed list"),
        ("https://evil.net/?r=example.com", "not in the allowed list"),
        ("bit.ly/abc", "domain bit.ly is not in the allowed list"),
        ("evil.com/login", "domain evil.com is not in the allowed list"),
        ("www.example.com.evil.net", "not in the allowed list"),
    ],
)
def test_bad_links(url, message):
    one_error(valid(variants={"en": {"text": f"go {url}"}}, buttons=[]), message)


@pytest.mark.parametrize(
    "text",
    [
        "Register at https://example.com.",
        "(see https://example.com/a)",
        "Is it https://example.com/a?",
        "mail us at help@example.com",
        "e.g. Rs.500 or 2.5 hours",
    ],
)
def test_text_around_links_is_not_part_of_them(text):
    assert errors(valid(variants={"en": {"text": text}}, buttons=[])) == []


def test_stored_links_drop_sentence_punctuation():
    data = valid(
        variants={"en": {"text": "Go to https://example.com/a. Or (https://example.com/b)"}}
    )
    assert links(data) == ["https://example.com/a", "https://example.com/b"]


def test_links_in_no_name_text_are_checked():
    variant = {"text": "Hi {first_name}", "text_no_name": "see http://example.com"}
    one_error(valid(variants={"en": variant}, buttons=[]), "https://")


def test_links_are_listed_once():
    data = valid(variants={"en": {"text": "https://example.com/a https://example.com/a"}})
    assert links(data) == ["https://example.com/a"]
    assert links({"variants": None}) == []


# Buttons


def button(button_id="B1", labels=None, target_key="STEPS"):
    return {
        "button_id": button_id,
        "labels": labels or {"si": "ස", "en": "S"},
        "target_key": target_key,
    }


def test_at_most_13_buttons():
    assert errors(valid(buttons=[button(f"B{n}") for n in range(13)])) == []
    one_error(valid(buttons=[button(f"B{n}") for n in range(14)]), "at most 13")


@pytest.mark.parametrize("label", ["", " ", "x" * 21, None])
def test_label_length(label):
    one_error(valid(buttons=[button(labels={"si": "ස", "en": label})]), "labels.en")


def test_labels_must_be_a_mapping():
    found = errors(valid(buttons=[button(labels="Steps")]))
    assert found == [
        "buttons[1].labels.si: 1-20 characters",
        "buttons[1].labels.en: 1-20 characters",
    ]


def test_label_needed_for_every_variant_language():
    one_error(valid(buttons=[button(labels={"en": "S"})]), "labels.si")


def test_label_at_limit():
    assert errors(valid(buttons=[button(labels={"si": "ස" * 20, "en": "x" * 20})])) == []


def test_target_must_exist():
    one_error(valid(buttons=[button(target_key="NOPE")]), "target_key: no message NOPE")


@pytest.mark.parametrize("button_id", ["", "has space", "x" * 51, None, "BTN:x"])
def test_button_id_format(button_id):
    one_error(valid(buttons=[button(button_id)]), "button_id")


def test_button_ids_unique():
    one_error(valid(buttons=[button("A"), button("A")]), "used twice")


def test_button_id_of_another_enabled_message():
    one_error(valid(buttons=[button("TAKEN")]), "used by enabled message OFFER_LINK")
    assert errors(valid(buttons=[button("MINE")])) == []  # this message's own id


@pytest.mark.parametrize(
    "bad",
    [{"button_id": ["a"]}, {"target_key": ["STEPS"]}, {"target_key": {"a": 1}}, {"button_id": {}}],
)
def test_wrong_types_are_errors_not_crashes(bad):
    assert errors(valid(buttons=[button() | bad]))


def test_wrong_after_key_type_is_an_error():
    assert errors(valid(triggers=[{"phrase": "x", "after_key": {"a": 1}}]))


@pytest.mark.parametrize("buttons", ["x", [1]])
def test_buttons_shape(buttons):
    assert errors(valid(buttons=buttons))


# Triggers


@pytest.mark.parametrize("phrase", ["", "  ", "?!", "😀", None])
def test_trigger_phrase_not_empty(phrase):
    one_error(valid(triggers=[{"phrase": phrase}]), "phrase: empty")


def test_trigger_language():
    one_error(valid(triggers=[{"phrase": "x", "language": "fr"}]), "language")


def test_trigger_after_key_exists():
    one_error(valid(triggers=[{"phrase": "x", "after_key": "NOPE"}]), "after_key: no message NOPE")


@pytest.mark.parametrize("window", [0, -1, 1.5, "30", True, 100_001, 10**30])
def test_trigger_window(window):
    one_error(
        valid(triggers=[{"phrase": "x", "after_key": "OFFER_LINK", "window_min": window}]),
        "window_min",
    )


def test_trigger_window_needs_after_key():
    one_error(valid(triggers=[{"phrase": "x", "window_min": 5}]), "needs an after_key")


@pytest.mark.parametrize(
    "trigger",
    [
        {"phrase": "LINK EKA?", "language": "si-Latn"},  # same after normalization
        {"phrase": "link eka"},  # any language overlaps si-Latn
        {"phrase": "link eka", "language": "si-Latn", "after_key": "STEPS"},  # other is any context
        {"phrase": "hari", "after_key": "OFFER_LINK"},
        {"phrase": "hari", "language": "si"},  # other's language is any, context overlaps
    ],
)
def test_trigger_clashes_with_another_enabled_message(trigger):
    one_error(valid(triggers=[trigger]), "already triggers enabled message OFFER_LINK")


@pytest.mark.parametrize(
    "trigger",
    [
        {"phrase": "link eka", "language": "en"},  # other language
        {"phrase": "hari", "after_key": "STEPS"},  # other context
        {"phrase": "own phrase"},  # this message's own trigger
    ],
)
def test_trigger_without_clash(trigger):
    assert errors(valid(triggers=[trigger])) == []


def test_duplicate_trigger_in_one_message():
    found = one_error(
        valid(
            triggers=[
                {"phrase": "hari", "after_key": "OFFER_LINK", "window_min": 30},
                {"phrase": "HARI!", "after_key": "OFFER_LINK", "window_min": 5},
            ]
        ),
        "the same phrase, language, and context as triggers[1]",
        catalog=replace(CATALOG, triggers=()),
    )
    assert found.startswith("triggers[2]")


def test_same_phrase_for_other_languages_in_one_message():
    triggers = [{"phrase": "link", "language": "si"}, {"phrase": "link", "language": "en"}]
    assert errors(valid(triggers=triggers)) == []


@pytest.mark.parametrize("triggers", ["x", [1]])
def test_triggers_shape(triggers):
    assert errors(valid(triggers=triggers))


# Description


def test_description_required_for_the_model():
    one_error(valid(description="too short"), "20-500 characters")
    one_error(valid(description="x" * 501), "20-500 characters")
    assert errors(valid(description="x" * 20)) == []


def test_description_optional_for_rules_only():
    assert errors(valid(description="", model_available=False)) == []
    one_error(valid(description="x" * 501, model_available=False), "at most 500")


def test_link_message_flag():
    assert errors(valid(link_message=True)) == []
    one_error(valid(link_message="yes"), "link_message: true or false")


def test_description_and_flag_types():
    one_error(valid(description=5, model_available=False), "description: must be text")
    one_error(valid(model_available="yes"), "model_available")


def test_all_errors_are_reported_together():
    data = valid(
        variants={"en": {"text": "{x} http://example.com"}},
        buttons=[button(target_key="NOPE")],
        triggers=[{"phrase": ""}],
        description="",
    )
    assert len(errors(data)) >= 5


# --- versions and the import tool, without a database ------------------------------------


def test_clean_keeps_known_fields_in_a_fixed_shape():
    from app.messages.versions import clean

    stored = clean(
        {
            "description": "  why  ",
            "variants": {
                "en": {"text": "Hi", "junk": 1},
                "si": {"text": " "},
                "si-Latn": {"text": "Hi {first_name}", "text_no_name": "Hi"},
            },
            "buttons": [
                {
                    "button_id": "A",
                    "labels": {"en": " Go ", "si-Latn": "Yamu", "fr": "x"},
                    "target_key": "K",
                }
            ],
            "triggers": [{"phrase": "hari", "extra": 1}],
            "unknown": True,
        },
        ("si", "si-Latn", "en"),
    )
    assert stored == {
        "description": "why",
        "link_message": False,
        "files_first": False,
        "variants": {
            "si-Latn": {"text": "Hi {first_name}", "text_no_name": "Hi"},
            "en": {"text": "Hi"},
        },
        "buttons": [
            {"button_id": "A", "labels": {"si-Latn": "Yamu", "en": "Go"}, "target_key": "K"}
        ],
        "triggers": [{"phrase": "hari", "language": None, "after_key": None, "window_min": None}],
    }


def test_as_data_matches_the_save_shape():
    from app.messages.versions import as_data

    message = SimpleNamespace(name="N", model_available=True)
    version = SimpleNamespace(
        description="d",
        link_message=True,
        variants={"en": {}},
        buttons=[1],
        triggers=[2],
        files_first=True,
    )
    assert as_data(message, version) == {
        "name": "N",
        "model_available": True,
        "description": "d",
        "link_message": True,
        "files_first": True,
        "variants": {"en": {}},
        "buttons": [1],
        "triggers": [2],
    }


def test_invalid_message_lists_every_error():
    from app.messages.versions import InvalidMessage

    exc = InvalidMessage(["a", "b"])
    assert (exc.errors, str(exc)) == (["a", "b"], "a; b")


@pytest.mark.parametrize(
    ("domain", "ok"),
    [("example.com", True), ("a.b.example.lk", True), ("example", False), ("https://x.com", False)],
)
def test_import_domain_format(domain, ok):
    from app.tools.messages import DOMAIN_RE

    assert bool(DOMAIN_RE.fullmatch(domain)) is ok


def test_cli_needs_a_command():
    from app.tools.messages import main

    with pytest.raises(SystemExit) as caught:
        main([])
    assert caught.value.code == 2


# --- Browser Pages: the numbered button list must fit with the text (design §33) -----------


def _with_buttons(text: str, label: str = "Yes") -> dict:
    return {
        "variants": {"en": {"text": text}},
        "buttons": [{"button_id": "B1", "labels": {"en": label}, "target_key": "OTHER"}],
    }


BROWSER = Catalog(keys=frozenset({"MSG", "OTHER"}), languages=("en",), numbered_list=True)


def test_numbered_list_must_fit_on_a_browser_page():
    room = 2000 - len("\n\n1. Yes")
    assert validate_version(_with_buttons("a" * room), "MSG", BROWSER) == []
    errors = validate_version(_with_buttons("a" * (room + 1)), "MSG", BROWSER)
    assert errors == ["variants.en.text: over 2,000 characters with the numbered button list"]
    messenger = replace(BROWSER, numbered_list=False)
    assert validate_version(_with_buttons("a" * (room + 1)), "MSG", messenger) == []


def test_numbered_list_counts_the_longest_name():
    text = "{first_name} " + "a" * (2000 - len("\n\n1. Yes") - len("{first_name} "))
    data = _with_buttons(text)
    data["variants"]["en"]["text_no_name"] = "Hi"
    assert any("numbered button list" in e for e in validate_version(data, "MSG", BROWSER))
