"""Model client, token estimate, and shadow queueing without a database (plan S12).
The decide flow with the fake Gateway is in tests/integration/test_model.py.
"""

import json
import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from pydantic import SecretStr

from app.config import get_settings
from app.jobs.celery_app import app as celery
from app.routing import acceptance, context, model_client, shadow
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
    assert "providerOptions" not in body  # no Gateway tags: each is billed (design §10.1)


def test_sinhala_stays_sinhala_in_the_request():
    body = model_client.request_body({"t": "හරි"}, [], "shadow", RID, 60)
    assert "හරි" in body["messages"][1]["content"]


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
    # The wait or the HTTP request itself gives up first: both are a timeout.
    assert str(RID) in caplog.text and "Timeout" in caplog.text


def test_select_without_a_connection_is_rejected_at_no_cost(monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_gateway_base_url", "http://127.0.0.1:9")
    got = model_client.select({}, KEYS, "live", RID, 60)
    assert (got.status, got.tokens_in, got.tokens_out) == ("rejected", 0, 0)


def test_a_call_still_queued_at_the_timeout_is_never_sent(gateway_settings, monkeypatch):
    busy = threading.Event()
    pool = ThreadPoolExecutor(max_workers=1)
    pool.submit(busy.wait, 5)  # the only thread is taken
    monkeypatch.setattr(model_client, "CALLS", pool)
    monkeypatch.setattr(model_client, "TIMEOUT", 0.2)
    assert model_client.select({}, KEYS, "live", RID, 60).status == "timeout"
    busy.set()
    pool.shutdown(wait=True)
    assert gateway_settings.calls() == []


def test_estimate_request_counts_the_schema_keys():
    content = {"turns": []}
    few = context.estimate_request(content, ["A"])
    many = context.estimate_request(content, [f"KEY_{i:03}" for i in range(40)])
    assert many - few >= 40 * 3  # each key adds at least three tokens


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


def test_shadow_task_is_registered_and_runs_at_most_once():
    assert shadow.shadow_select.name in celery.tasks
    assert "app.routing.shadow" in celery.conf.include
    assert (shadow.shadow_select.acks_late, shadow.shadow_select.reject_on_worker_lost) == (
        False, False,
    )  # fmt: skip


# --- Acceptance rules (design §10.4) --------------------------------------------------------


LANGS = ("si", "si-Latn", "en")


@pytest.mark.parametrize(
    ("result", "reason"),
    [
        (ModelOutcome(status="invalid"), "MODEL_INVALID"),
        (ModelOutcome(status="timeout"), "MODEL_TIMEOUT"),
        (ModelOutcome(status="rejected"), "MODEL_REJECTED"),
        (ModelOutcome(status="budget_rejected"), "MODEL_REJECTED"),
        (ModelOutcome(status="ok", choice="HANDOFF", suitability="high"), "MODEL_HANDOFF"),
        (ModelOutcome(status="ok", choice="SEND_LINK", suitability="medium"), "MODEL_WEAK"),
        (ModelOutcome(status="ok", choice="SEND_LINK", suitability="low"), "MODEL_WEAK"),
    ],
)
def test_judge_reasons_before_any_lookup(monkeypatch, result, reason):
    monkeypatch.setattr(acceptance, "get_setting", lambda *_: "high")
    assert acceptance.judge(None, result, "si", "detected", "p1", LANGS).reason == reason


@pytest.mark.parametrize(
    ("minimum", "suitability", "weak"),
    [("medium", "medium", False), ("medium", "low", True), ("low", "low", False),
     ("nonsense", "medium", True)],  # an unknown setting means the strictest, high
)  # fmt: skip
def test_judge_threshold(monkeypatch, minimum, suitability, weak):
    monkeypatch.setattr(acceptance, "get_setting", lambda *_: minimum)

    class NoMessage:
        def execute(self, *_):
            return self

        def one_or_none(self):
            return None

    result = ModelOutcome(status="ok", choice="SEND_LINK", suitability=suitability)
    reason = acceptance.judge(NoMessage(), result, "si", "detected", "p1", LANGS).reason
    assert reason == ("MODEL_WEAK" if weak else "MODEL_INVALID")


# --- Decisions API (decision models such as Jev, S21) ---------------------------------------


def decision(choice="SEND_LINK", p=0.9, language="si", status=200, **extra) -> httpx.Response:
    body = {
        "answers": [
            {"type": "choice", "name": "choice", "choice": choice,
             "probabilities": [{"value": choice, "probability": p},
                               {"value": "x", "probability": 0}]},
            {"type": "choice", "name": "language", "choice": language},
        ],
        "usage": {"input_tokens": 484, "output_tokens": 93},
        "provider_metadata": {"gateway": {"cost": "0.000020328"}},
        **extra,
    }  # fmt: skip
    return httpx.Response(status, json=body)


def test_decision_body(monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_model", "typesafe-ai/jev")
    content = {"known_language": "si", "turns": [{"from": "customer", "text": "හරි"}],
               "candidates": [{"key": "SEND_LINK", "description": "Sends the link."}]}  # fmt: skip
    body = model_client.decision_body(content, ["SEND_LINK", "STEPS"], "eval", RID)
    assert body["model"] == "typesafe-ai/jev"
    text, state = body["input"][0]["content"]
    assert (text["type"], text["text"]) == ("input_text", model_client.SYSTEM_PROMPT)
    assert state == {"type": "input_json", "data": {"known_language": "si",
                                                   "turns": content["turns"]}}  # fmt: skip
    choice, language = body["questions"]
    assert [c["value"] for c in choice["choices"]] == ["SEND_LINK", "STEPS", "HANDOFF"]
    assert choice["choices"][0]["description"] == "Sends the link."
    assert choice["choices"][1]["description"] == "STEPS"  # no description: the key
    assert [c["value"] for c in language["choices"]] == ["si", "si-Latn", "en", "unknown"]
    assert "providerOptions" not in body


@pytest.mark.parametrize(
    ("p", "suitability"),
    [(0.95, "high"), (0.9, "high"), (0.89, "medium"), (0.6, "medium"), (0.49, "low")],
)
def test_parse_decision(p, suitability):
    got = model_client.parse_decision(decision(p=p), KEYS)
    assert (got.status, got.choice, got.language, got.suitability) == (
        "ok", "SEND_LINK", "si", suitability)  # fmt: skip
    assert (got.tokens_in, got.tokens_out, got.cost_micro) == (484, 93, 21)
    assert got.probability == p  # kept, so evaluation can tune the cut-off


def test_parse_decision_handoff_and_odd_language():
    got = model_client.parse_decision(decision("HANDOFF", language="fr"), KEYS)
    assert (got.status, got.choice, got.language) == ("ok", "HANDOFF", "unknown")


@pytest.mark.parametrize(
    "response",
    [
        decision("NOT_A_KEY"),
        decision(p="0.9"),
        decision(p=True),
        httpx.Response(200, json={"answers": [{"type": "refusal", "name": "choice"}]}),
        httpx.Response(200, json={"answers": None, "usage": {"input_tokens": "1"}}),
    ],
)
def test_parse_decision_invalid(response):
    assert model_client.parse_decision(response, KEYS).status == "invalid"


@pytest.mark.parametrize(
    "response",
    [httpx.Response(200, content=b"not json"), httpx.Response(200, json=["x"])],
)
def test_parse_decision_broken_bodies(response):
    assert model_client.parse_decision(response, KEYS).status == "invalid"


@pytest.mark.parametrize(("status", "expected"), [(402, "budget_rejected"), (500, "rejected")])
def test_parse_decision_errors(status, expected):
    assert model_client.parse_decision(decision(status=status), KEYS).status == expected


@pytest.mark.parametrize(
    ("cost", "micro"), [(None, None), ("free", None), (True, None), (5, 5_000_000), (0.00002, 20)]
)
def test_decision_cost_as_a_string_or_a_number(cost, micro):
    got = model_client.parse_decision(decision(provider_metadata={"gateway": {"cost": cost}}), KEYS)
    assert (got.status, got.cost_micro) == ("ok", micro)


def test_the_billed_total_with_surcharges_counts():
    """The Gateway bills extras such as tag writes on top of the model (design §10.1)."""
    gateway = {"cost": "0.000013146", "gatewayCost": "0.000163146"}
    got = model_client.parse_decision(decision(provider_metadata={"gateway": gateway}), KEYS)
    assert got.cost_micro == 164
    usage = USAGE | {"cost": 0.0000146, "gateway_cost": 0.0001646}
    assert parse(ok(answer(), usage), KEYS).cost_micro == 165


def test_select_uses_the_decisions_api(gateway_settings, monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_api", "decisions")
    gateway_settings.script({"language": "si-Latn", "choice": "STEPS", "suitability": "medium",
                             "cost": 0.00002})  # fmt: skip
    got = model_client.select({"turns": [], "candidates": []}, KEYS, "shadow", RID, 60)
    assert (got.status, got.choice, got.language, got.suitability) == (
        "ok", "STEPS", "si-Latn", "medium")  # fmt: skip
    assert got.cost_micro == 20
    (call,) = gateway_settings.calls("/decisions")
    assert call["headers"]["authorization"] == "Bearer eval-key"
    assert call["body"]["questions"][0]["name"] == "choice"
