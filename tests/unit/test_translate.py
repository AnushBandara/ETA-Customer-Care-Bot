"""The translation request and answer checks (design §28.3)."""

import json
import uuid

import httpx

from app.routing import translate


def answer(content, status=200, usage=None):
    body = {
        "choices": [{"message": {"content": content}}],
        "usage": usage or {"prompt_tokens": 50, "completion_tokens": 10, "cost": 0.00002},
    }
    return httpx.Response(status, json=body)  # fmt: skip


def test_request_body_is_strict_and_tagged(monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "translate_model", "google/gemini-2.5-flash-lite")
    rid = uuid.uuid4()
    body = translate.request_body(["link eka ewanna"], "live", rid, 800)
    assert body["model"] == "google/gemini-2.5-flash-lite" and body["temperature"] == 0
    assert body["max_tokens"] == 800
    assert json.loads(body["messages"][1]["content"]) == {"messages": ["link eka ewanna"]}
    assert body["messages"][0]["content"] == translate.SYSTEM_PROMPT
    schema = body["response_format"]["json_schema"]
    assert schema["strict"] is True and schema["name"] == "translation"
    assert "providerOptions" not in body


def test_parse_ok_and_cost():
    got = translate.parse(answer(json.dumps({"translations": [" Send the link "]})), 1)
    assert (got.status, got.translations, got.cost_micro) == ("ok", ["Send the link"], 20)
    assert (got.tokens_in, got.tokens_out, got.attempt_outcome) == (50, 10, "translated")
    usage = {"prompt_tokens": 50, "completion_tokens": 10, "cost": 0.00002, "gateway_cost": 0.00017}
    billed = translate.parse(answer(json.dumps({"translations": ["x"]}), usage=usage), 1)
    assert billed.cost_micro == 170  # with the Gateway's surcharges (design §10.1)


def test_parse_refusals_and_bad_answers():
    assert translate.parse(httpx.Response(402, json={}), 1).status == "budget_rejected"
    assert translate.parse(httpx.Response(500, json={}), 1).status == "rejected"
    for content in (
        "not json",
        json.dumps({"other": []}),
        json.dumps({"translations": "x"}),
        json.dumps({"translations": ["a", "b"]}),
        json.dumps({"translations": [""]}),
        json.dumps({"translations": ["x" * 2001]}),
        json.dumps({"translations": [1]}),
    ):
        assert translate.parse(answer(content), 1).status == "invalid", content  # fmt: skip
    assert translate.parse(httpx.Response(200, content=b"<html>"), 1).status == "invalid"


def test_swap_keeps_bot_turns_and_order():
    content = {"known_language": "si-Latn", "candidates": [],
               "turns": [{"from": "customer", "text": "a"}, {"from": "bot", "message_key": "K"},
                         {"from": "customer", "text": "b"}]}  # fmt: skip
    assert translate.customer_texts(content) == ["a", "b"]
    swapped = translate.swap(content, ["A", "B"])
    assert swapped["turns"] == [{"from": "customer", "text": "A"},
                                {"from": "bot", "message_key": "K"},
                                {"from": "customer", "text": "B"}]  # fmt: skip
    assert content["turns"][0]["text"] == "a"  # the original is not changed
