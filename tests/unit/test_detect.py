"""The AI language detector: request bodies, answer checks, and phase 0's rules (§29)."""

import json
import uuid

import httpx
import pytest
from pydantic import SecretStr

from app.config import get_settings
from app.routing import detect
from app.routing.language import Detection
from app.routing.model_client import BUILTIN

RID = uuid.uuid4()
CODES = ("si", "si-Latn", "en")
TAMIL = (*BUILTIN, ("ta", "Tamil", "Tamil"))


def chat(content, status=200, usage=None) -> httpx.Response:
    body = {
        "choices": [{"message": {"content": content}}],
        "usage": usage or {"prompt_tokens": 85, "completion_tokens": 11, "cost": 0.0000146},
    }
    return httpx.Response(status, json=body)


def decision(language, probability=0.9, status=200, **extra) -> httpx.Response:
    body = {
        "answers": [{"type": "choice", "name": "language", "choice": language,
                     "probabilities": [{"value": language, "probability": probability},
                                       {"value": "x", "probability": 0.01}]}],
        "usage": {"input_tokens": 430, "output_tokens": 48},
        "provider_metadata": {"gateway": {"cost": "0.000018", "gatewayCost": "0.000018"}},
        **extra,
    }  # fmt: skip
    return httpx.Response(status, json=body)


def test_chat_body_offers_only_the_pages_languages_and_unknown(monkeypatch):
    monkeypatch.setattr(get_settings(), "detect_model", "google/gemini-2.5-flash-lite")
    body = detect.chat_body("mata link eka", TAMIL, 60)
    assert (body["model"], body["temperature"], body["max_tokens"]) == (
        "google/gemini-2.5-flash-lite", 0, 60)  # fmt: skip
    assert body["messages"][0]["content"] == detect.PROMPT
    assert json.loads(body["messages"][1]["content"]) == {"text": "mata link eka"}
    schema = body["response_format"]["json_schema"]
    assert (schema["strict"], schema["name"]) == (True, "language")
    enum = schema["schema"]["properties"]["language"]["enum"]
    assert enum == ["si", "si-Latn", "en", "ta", "unknown"]
    assert "providerOptions" not in body  # no Gateway tags (§10.1)


def test_decision_body_asks_one_language_question(monkeypatch):
    monkeypatch.setattr(get_settings(), "detect_model", "typesafe-ai/jev-1.14.0")
    body = detect.decision_body("හරි", BUILTIN)
    text, data = body["input"][0]["content"]
    assert (text["text"], data["data"]) == (detect.PROMPT, {"text": "හරි"})
    (question,) = body["questions"]
    assert question["name"] == "language"
    assert [c["value"] for c in question["choices"]] == ["si", "si-Latn", "en", "unknown"]
    assert "providerOptions" not in body


def test_parse_chat():
    got = detect.parse_chat(chat('{"language": "si-Latn"}'), CODES)
    assert (got.status, got.language, got.cost_micro, got.tokens_in) == ("ok", "si-Latn", 15, 85)
    assert (got.attempt_outcome, got.event_status) == ("detected", "ok")
    unknown = detect.parse_chat(chat('{"language": "unknown"}'), CODES)
    assert (unknown.status, unknown.language, unknown.attempt_outcome) == (
        "unknown", None, "detected")  # fmt: skip


@pytest.mark.parametrize(
    "content", ['{"language": "ta"}', '{"lang": "en"}', "not json", '{"language": 5}', "[]"]
)
def test_parse_chat_bad_answers_are_invalid_and_keep_usage(content):
    got = detect.parse_chat(chat(content), CODES)
    assert (got.status, got.language, got.tokens_in) == ("invalid", None, 85)


def test_parse_chat_counts_the_billed_total():
    usage = {"prompt_tokens": 85, "completion_tokens": 11, "cost": 0.0000146,
             "gateway_cost": 0.0001646}  # fmt: skip
    assert detect.parse_chat(chat('{"language": "en"}', usage=usage), CODES).cost_micro == 165


@pytest.mark.parametrize(
    ("status", "expected", "event"),
    [(402, "budget_rejected", "no_budget"), (500, "rejected", "rejected"),
     (400, "rejected", "rejected")],
)  # fmt: skip
def test_refusals(status, expected, event):
    for got in (detect.parse_chat(chat("{}", status), CODES),
                detect.parse_decision(decision("en", status=status), CODES)):  # fmt: skip
        assert (got.status, got.event_status) == (expected, event)


def test_parse_chat_without_json_is_invalid():
    assert detect.parse_chat(httpx.Response(200, text="oops"), CODES).status == "invalid"


def test_parse_decision_and_the_probability_floor():
    got = detect.parse_decision(decision("si", 0.92), CODES)
    assert (got.status, got.language, got.probability, got.cost_micro) == ("ok", "si", 0.92, 18)
    weak = detect.parse_decision(decision("si-Latn", 0.49), CODES)
    assert (weak.status, weak.language, weak.probability) == ("unknown", None, 0.49)
    assert detect.parse_decision(decision("si-Latn", 0.49), CODES, 0.4).status == "ok"
    assert detect.parse_decision(decision("unknown", 1), CODES).status == "unknown"


@pytest.mark.parametrize(
    "response",
    [
        decision("ta"),  # out of list
        decision("en", probability="high"),
        decision("en", probability=True),
        httpx.Response(200, content=b'{"answers": [{"type": "choice", "name": "language", '
                       b'"choice": "en", "probabilities": [{"value": "en", '
                       b'"probability": NaN}]}]}'),
        httpx.Response(200, json={"answers": [{"type": "refusal", "name": "language"}],
                                  "usage": {"input_tokens": 1, "output_tokens": 1}}),
        httpx.Response(200, json={"answers": []}),
        httpx.Response(200, json={"answers": [{"type": "choice", "name": "language",
                                               "choice": "en", "probabilities": 5}]}),
        httpx.Response(200, json={"answers": None}),
        httpx.Response(200, json=[]),
        httpx.Response(200, text="oops"),
    ],
)  # fmt: skip
def test_parse_decision_bad_answers_are_invalid(response):
    assert detect.parse_decision(response, CODES).status == "invalid"


@pytest.fixture
def gateway_settings(monkeypatch, fake_gateway):
    settings = get_settings()
    monkeypatch.setattr(settings, "ai_gateway_base_url", f"{fake_gateway.url}/v1")
    monkeypatch.setattr(settings, "ai_gateway_key_live", SecretStr("live-key"))
    monkeypatch.setattr(settings, "ai_gateway_key_eval", SecretStr("eval-key"))
    return fake_gateway


@pytest.mark.parametrize(("purpose", "key"), [("live", "live-key"), ("eval", "eval-key")])
def test_detect_language_on_the_chat_api(gateway_settings, monkeypatch, purpose, key):
    monkeypatch.setattr(get_settings(), "detect_api", "chat")
    gateway_settings.script({"language": "si"})
    got = detect.detect_language("හරි", BUILTIN, purpose, RID, 60)
    assert (got.status, got.language) == ("ok", "si")
    (call,) = gateway_settings.calls("/chat/completions")
    assert call["headers"]["authorization"] == f"Bearer {key}"


def test_detect_language_on_the_decisions_api(gateway_settings, monkeypatch):
    monkeypatch.setattr(get_settings(), "detect_api", "decisions")
    gateway_settings.script({"language": "si-Latn", "probability": 0.3})
    assert detect.detect_language("hari", BUILTIN, "live", RID, 60, 0.5).status == "unknown"
    gateway_settings.script({"language": "si-Latn", "probability": 0.8})
    got = detect.detect_language("hari", BUILTIN, "live", RID, 60, 0.5)
    assert (got.status, got.language) == ("ok", "si-Latn")
    assert [q["name"] for q in gateway_settings.calls("/decisions")[0]["body"]["questions"]] == [
        "language"
    ]


def test_detect_language_gives_up_after_the_timeout(gateway_settings, monkeypatch):
    monkeypatch.setattr(detect, "TIMEOUT", 0.3)
    gateway_settings.script({"timeout": True})
    assert detect.detect_language("x", BUILTIN, "live", RID, 60).status == "timeout"


def test_detect_language_without_a_connection_costs_nothing(monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_gateway_base_url", "http://127.0.0.1:9")
    got = detect.detect_language("x", BUILTIN, "live", RID, 60)
    assert (got.status, got.tokens_in, got.tokens_out, got.event_status) == (
        "rejected", 0, 0, "rejected")  # fmt: skip


SURE = Detection("si", True, False, "sinhala_script")
UNSURE = Detection("unknown", False, False, "unclear")


@pytest.mark.parametrize(
    ("detector", "local", "expected"),
    [
        ("words", UNSURE, False),
        ("ai_unsure", SURE, False),
        ("ai_unsure", UNSURE, True),
        ("ai_unsure", Detection("ta", True, False, "script"), True),  # not a Page language
        ("ai_always", SURE, True),
        ("ai_always", UNSURE, True),
        ("ai_always", Detection("unknown", False, True, "affirmation"), False),  # bare "ok"
        ("ai_unsure", Detection("unknown", False, False, "no_letters"), False),  # 👍 or 123
        ("anything else", UNSURE, False),
    ],
)  # fmt: skip
def test_wants_ai(detector, local, expected):
    assert detect.wants_ai(detector, local, CODES) is expected


class FakeSession:
    def __init__(self, value):
        self.value = value

    def scalar(self, _):
        return self.value


@pytest.mark.parametrize(
    ("stored", "expected"),
    [(None, 0.5), (0.7, 0.7), ("0.3", 0.3), (0, 0.0), (1.5, 0.5), (-1, 0.5), ("x", 0.5),
     ([1], 0.5)],
)  # fmt: skip
def test_min_probability_setting(stored, expected):
    assert detect.min_probability(FakeSession(stored)) == expected
