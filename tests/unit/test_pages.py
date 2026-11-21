"""Multiple Pages and added languages without a database (design §26, plan S24)."""

from types import SimpleNamespace

import httpx
import pytest
import respx

from app import pages
from app.config import get_settings
from app.meta import tokens
from app.routing import acceptance, model_client
from app.routing.language import SCRIPTS, detect
from app.routing.model_client import BUILTIN, ModelOutcome

GRAPH = "https://graph.facebook.com/v23.0"


# --- tokens -----------------------------------------------------------------------------------


def test_token_round_trip_never_stores_the_token_in_clear():
    blob = tokens.encrypt("EAAB-secret")
    assert b"EAAB-secret" not in blob
    assert tokens.decrypt(blob) == "EAAB-secret"
    assert tokens.decrypt(memoryview(blob)) == "EAAB-secret"  # as the database returns it


def test_token_from_another_key_is_refused(monkeypatch):
    blob = tokens.encrypt("EAAB-secret")
    other = "YW5vdGhlci1rZXktZm9yLWEtdGVzdC0zMi1ieXRlcyE="  # 32 bytes, another key
    monkeypatch.setenv("PAGE_TOKEN_KEY", other)
    get_settings.cache_clear()
    try:
        with pytest.raises(tokens.TokenKeyError, match="cannot be read"):
            tokens.decrypt(blob)
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


@pytest.mark.parametrize(("value", "message"), [("", "not set"), ("short", "not a valid")])
def test_missing_or_bad_key_fails_clearly(monkeypatch, value, message):
    monkeypatch.setenv("PAGE_TOKEN_KEY", value)
    get_settings.cache_clear()
    try:
        with pytest.raises(tokens.TokenKeyError, match=message):
            tokens.encrypt("x")
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


# --- checking a token with Meta -------------------------------------------------------------


@respx.mock
def test_check_token_asks_meta_which_page_it_is():
    route = respx.get(f"{GRAPH}/me").mock(
        return_value=httpx.Response(200, json={"id": "555", "name": "Shop LK"})
    )
    assert pages.check_token("  tok  ") == pages.Checked("555", "Shop LK")
    assert route.calls.last.request.headers["authorization"] == "Bearer tok"


@respx.mock
@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (httpx.Response(400, json={"error": {"code": 190, "message": "x"}}), "did not accept"),
        (httpx.Response(200, json={"name": "no id"}), "did not say"),
        (httpx.Response(200, text="not json"), "did not say"),
    ],
)
def test_check_token_problems_are_plain(answer, message):
    respx.get(f"{GRAPH}/me").mock(return_value=answer)
    with pytest.raises(pages.PageError, match=message):
        pages.check_token("tok")


def test_an_empty_token_is_refused_without_a_call():
    with pytest.raises(pages.PageError, match="Paste"):
        pages.check_token("   ")


@respx.mock
def test_subscribe_failure_is_a_page_error():
    respx.post(f"{GRAPH}/555/subscribed_apps").mock(
        return_value=httpx.Response(403, json={"error": {"code": 200, "message": "x"}})
    )
    with pytest.raises(pages.PageError, match="did not subscribe"):
        pages.subscribe("tok", "555")


@pytest.mark.parametrize(
    ("code", "ok"), [("ta", True), ("hi", True), ("si-Latn", True), ("TA", False), ("t", False),
                     ("tamil", False), ("ta-", False)],
)  # fmt: skip
def test_language_codes(code, ok):
    assert bool(pages.CODE_RE.fullmatch(code)) is ok


def test_builtin_pages_need_no_query_for_scripts():
    page = SimpleNamespace(languages=["si", "si-Latn", "en"])
    assert pages.detection_scripts(None, page) == {}


# --- detection by alphabet ------------------------------------------------------------------


def test_an_added_language_is_recognized_by_its_alphabet():
    found = detect("வணக்கம், எப்படி இருக்கிறீர்கள்?", {"ta": "Taml"})
    assert (found.language, found.confident, found.reason) == ("ta", True, "script")


def test_without_its_alphabet_the_text_is_unclear():
    assert detect("வணக்கம் எப்படி", None).language == "unknown"


def test_a_few_letters_of_another_alphabet_do_not_count():
    # Mostly English with one Tamil word: below the 30% share, so not Tamil.
    found = detect("please send the download link for the app வணக்கம்", {"ta": "Taml"})
    assert found.language != "ta"


def test_builtin_sinhala_still_wins_with_added_languages():
    assert detect("මේකෙන් සල්ලි හොයන්නේ කොහොමද?", {"ta": "Taml"}).language == "si"


def test_every_script_names_a_unicode_word():
    assert all(word.isupper() for word in SCRIPTS.values())


# --- the model sees the Page's languages ----------------------------------------------------


def test_builtin_prompt_is_word_for_word_what_s21_evaluated():
    assert model_client.system_prompt() == model_client.SYSTEM_PROMPT
    assert "Sinhala script (si), Singlish (si-Latn), or English (en)." in model_client.SYSTEM_PROMPT
    assert model_client.language_choices() == list(model_client.LANGUAGE_CHOICES)


@pytest.mark.parametrize(
    ("languages", "line"),
    [
        (BUILTIN[:1], "Customers write in Sinhala script (si)."),
        (BUILTIN[1:], "Customers write in Singlish (si-Latn) or English (en)."),
        (
            BUILTIN[2:] + (("ta", "Tamil", "Tamil"),),
            "Customers write in English (en) or Tamil (ta).",
        ),
    ],
)
def test_prompt_names_the_pages_languages(languages, line):
    assert model_client.system_prompt(languages).splitlines()[1] == line


def test_schema_and_choices_offer_only_the_pages_languages():
    languages = (("en", "English", "English"), ("ta", "Tamil", "Tamil"))
    schema = model_client.response_schema(["A"], languages)
    assert schema["properties"]["language"]["enum"] == ["en", "ta", "unknown"]
    assert [c["value"] for c in model_client.language_choices(languages)] == ["en", "ta", "unknown"]


def test_a_chat_answer_in_another_language_is_invalid():
    content = '{"language": "ta", "choice": "A", "suitability": "high"}'
    body = {"choices": [{"message": {"content": content}}], "usage": {}}
    outcome = model_client.parse(httpx.Response(200, json=body), ["A"])
    assert outcome.status == "invalid"
    allowed = model_client.codes((("ta", "Tamil", "Tamil"),))
    assert model_client.parse(httpx.Response(200, json=body), ["A"], allowed).language == "ta"


class OneMessage:
    def execute(self, *_):
        return self

    def one_or_none(self):
        return SimpleNamespace(id=1, model_available=True)


def test_model_language_with_the_ai_off_goes_to_staff(monkeypatch):
    # The rules had no language; the model says Tamil, but the AI is off for Tamil (§26.4).
    monkeypatch.setattr(acceptance, "get_setting", lambda *_: "high")
    result = ModelOutcome(status="ok", choice="A", suitability="high", language="ta")
    verdict = acceptance.judge(OneMessage(), result, None, "unclear", "p1", ("en",))
    assert verdict.reason == "LANGUAGE_UNCLEAR"


# --- the webhook's list of connected Pages ---------------------------------------------------


def test_connected_ids_reload_rules(monkeypatch):
    from contextlib import contextmanager

    loads = []

    class Session:
        def scalars(self, _query):
            loads.append(1)
            return ["a"]

    @contextmanager
    def tx():
        yield Session()

    clock = [1000.0]
    monkeypatch.setattr(pages, "transaction", tx)
    monkeypatch.setattr(pages.time, "monotonic", lambda: clock[0])
    pages.forget_connected()
    try:
        assert pages.connected_ids() == {"a"} and len(loads) == 1
        clock[0] += 1
        assert pages.connected_ids(["a"]) == {"a"} and len(loads) == 1  # known: cached
        assert pages.connected_ids(["b"]) == {"a"} and len(loads) == 1  # unknown, too soon
        clock[0] += 5
        pages.connected_ids(["b"])
        assert len(loads) == 2  # an unknown Page reloads the list
        clock[0] += 31
        pages.connected_ids()
        assert len(loads) == 3  # and it is reloaded every half minute anyway
    finally:
        pages.forget_connected()
