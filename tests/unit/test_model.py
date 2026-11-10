"""Model client, token estimate, and shadow queueing without a database (plan S12).
The decide flow with the fake Gateway is in tests/integration/test_model.py.
"""

import json
import logging
import uuid

import httpx
import pytest
from pydantic import SecretStr

from app.config import get_settings
from app.jobs.celery_app import app as celery
from app.routing import context, model_client, shadow
from app.routing.model_client import ModelOutcome, parse

KEYS = ["SEND_LINK", "STEPS"]
RID = uuid.UUID("00000000-0000-4000-8000-000000000001")


def ok(content, usage=None, status=200) -> httpx.Response:
    body = {"choices": [{"message": {"content": content}}]}
    if usage is not None:
        body["usage"] = usage
    return httpx.Response(
        status, content=json.dumps(body).encode()
    )  # NaN allowed, as in JSON.parse


def answer(**fields) -> str:
    return json.dumps({"language": "si", "choice": "SEND_LINK", "suitability": "high", **fields})


USAGE = {"prompt_tokens": 300, "completion_tokens": 20}


def test_parse_a_selection_with_usage_and_cost():
    got = parse(ok(answer(), USAGE | {"cost": 0.00042}), KEYS)
    assert got == ModelOutcome(
        status="ok", language="si", choice="SEND_LINK", suitability="high",
        tokens_in=300, tokens_out=20, cost_micro=420,
    )  # fmt: skip
    assert got.attempt_outcome == "selected"


def test_parse_handoff():
    got = parse(ok(answer(choice="HANDOFF", suitability="low")), KEYS)
    assert (got.status, got.choice, got.attempt_outcome) == ("ok", "HANDOFF", "handoff")
    assert (got.tokens_in, got.cost_micro) == (None, None)


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        answer(choice="DROP_TABLES"),  # out of list
        answer(language="fr"),
        answer(suitability="certain"),
        json.dumps({"language": "si", "choice": "SEND_LINK"}),  # missing suitability
        json.dumps(["SEND_LINK"]),
        None,
    ],
)
def test_parse_malformed_answers_are_invalid_and_keep_usage(content):
    got = parse(ok(content, USAGE), KEYS)
    assert (got.status, got.tokens_in, got.tokens_out) == ("invalid", 300, 20)
    assert got.attempt_outcome == "invalid"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=[1, 2]),
        httpx.Response(200, json={"usage": "lots"}),
        httpx.Response(200, json={}),
        httpx.Response(200, json={"choices": []}),
    ],
)
def test_parse_broken_bodies(response):
    assert parse(response, KEYS).status == "invalid"


@pytest.mark.parametrize(
    ("status", "expected"), [(402, "budget_rejected"), (400, "rejected"), (429, "rejected"),
                             (500, "rejected"), (503, "rejected")],
)  # fmt: skip
def test_parse_errors(status, expected):
    got = parse(httpx.Response(status, json={"error": {}}), KEYS)
    assert (got.status, got.attempt_outcome, got.cost_micro) == (expected, expected, None)


@pytest.mark.parametrize(
    ("cost", "micro"),
    [(0.00042, 420), (0.0000001, 1), (0, 0), (1, 1_000_000), (-0.1, None), ("0.1", None),
     (True, None), (float("nan"), None), (float("inf"), None), (None, None)],
)  # fmt: skip
def test_cost_to_micro_rounds_up_and_ignores_odd_values(cost, micro):
    assert parse(ok(answer(), USAGE | {"cost": cost}), KEYS).cost_micro == micro


@pytest.mark.parametrize("usage", [{"prompt_tokens": "300", "completion_tokens": 20}, {}])
def test_usage_that_is_not_two_whole_numbers_is_ignored(usage):
    got = parse(ok(answer(), usage), KEYS)
    assert (got.tokens_in, got.tokens_out) == (None, None)


def test_request_body(monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_model", "test/model-1")
    content = {"known_language": "si", "turns": [], "candidates": []}
    body = model_client.request_body(content, KEYS, "live", RID, 60)
    assert (body["model"], body["temperature"], body["max_tokens"]) == ("test/model-1", 0, 60)
    system, user = body["messages"]
    assert (system["role"], system["content"]) == ("system", model_client.SYSTEM_PROMPT)
    assert (user["role"], json.loads(user["content"])) == ("user", content)
    schema = body["response_format"]["json_schema"]
    assert (schema["strict"], schema["schema"]["additionalProperties"]) == (True, False)
    properties = schema["schema"]["properties"]
    assert properties["choice"]["enum"] == ["SEND_LINK", "STEPS", "HANDOFF"]
    assert properties["language"]["enum"] == ["si", "si-Latn", "en", "unknown"]
    assert properties["suitability"]["enum"] == ["high", "medium", "low"]
    # Tags carry only the environment and the request id (design §10.1).
    assert body["providerOptions"] == {"gateway": {"tags": ["env:live", f"request:{RID}"]}}


def test_sinhala_stays_sinhala_in_the_request():
    body = model_client.request_body({"t": "හරි"}, [], "shadow", RID, 60)
    assert "හරි" in body["messages"][1]["content"]
    assert body["providerOptions"]["gateway"]["tags"][0] == "env:shadow"


@pytest.fixture
def gateway_settings(monkeypatch, fake_gateway):
    settings = get_settings()
    monkeypatch.setattr(settings, "ai_gateway_base_url", f"{fake_gateway.url}/v1")
    monkeypatch.setattr(settings, "ai_gateway_key_live", SecretStr("live-key"))
    monkeypatch.setattr(settings, "ai_gateway_key_eval", SecretStr("eval-key"))
    return fake_gateway


@pytest.mark.parametrize(("purpose", "key"), [("live", "live-key"), ("shadow", "eval-key")])
def test_select_uses_the_key_for_its_purpose(gateway_settings, purpose, key):
    gateway_settings.script({"language": "en", "choice": "STEPS", "suitability": "medium"})
    got = model_client.select({"turns": []}, KEYS, purpose, RID, 60)
    assert (got.status, got.choice, got.suitability) == ("ok", "STEPS", "medium")
    (call,) = gateway_settings.calls("/chat/completions")
    assert call["headers"]["authorization"] == f"Bearer {key}"


@pytest.mark.parametrize("key", [None, SecretStr("")])
def test_select_without_a_key_sends_no_authorization(gateway_settings, monkeypatch, key):
    monkeypatch.setattr(get_settings(), "ai_gateway_key_live", key)
    gateway_settings.script({"status": 401})
    assert model_client.select({}, KEYS, "live", RID, 60).status == "rejected"
    assert "authorization" not in gateway_settings.calls()[0]["headers"]


def test_select_gives_up_after_the_total_timeout(gateway_settings, monkeypatch, caplog):
    monkeypatch.setattr(model_client, "TIMEOUT", 0.3)
    gateway_settings.script({"timeout": True})
    with caplog.at_level(logging.INFO, "app.routing.model_client"):
        assert model_client.select({}, KEYS, "live", RID, 60).status == "timeout"
    assert str(RID) in caplog.text and "TimeoutError" in caplog.text


def test_select_connection_loss_counts_as_timeout(monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_gateway_base_url", "http://127.0.0.1:9")
    assert model_client.select({}, KEYS, "live", RID, 60).status == "timeout"


@pytest.mark.parametrize(
    ("text", "tokens"), [("", 0), ("abc", 1), ("abcd", 2), ("හරි", 3), ("a" * 3000, 1000)]
)
def test_estimate_tokens(text, tokens):
    assert context.estimate_tokens(text) == tokens


def test_shadow_enqueue_is_best_effort(monkeypatch, caplog):
    sent = []
    monkeypatch.setattr(shadow.shadow_select, "apply_async", lambda *a, **k: sent.append((a, k)))
    shadow.enqueue(7)
    assert sent == [(((7,),), {"queue": "maintenance"})]

    def down(*_, **__):
        raise ConnectionError("redis down")

    monkeypatch.setattr(shadow.shadow_select, "apply_async", down)
    shadow.enqueue(8)
    assert "shadow 8: not queued (ConnectionError)" in caplog.text


def test_shadow_task_is_registered():
    assert shadow.shadow_select.name in celery.tasks
    assert "app.routing.shadow" in celery.conf.include
