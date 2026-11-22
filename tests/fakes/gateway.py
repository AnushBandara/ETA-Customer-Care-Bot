"""Fake Vercel AI Gateway: OpenAI-compatible chat completions and the Decisions API used by
decision models such as Jev (design §10.1, §21.1).

Script shortcuts:
- `language`, `choice`, `suitability`: the model's JSON answer (defaults: en, HANDOFF, low)
- `content`: the raw message content instead, for malformed output
- `tokens_in`, `tokens_out`: usage counts
- `cost`: USD added as `usage.cost`
- `status` 402 without a body: a budget (insufficient credits) error; other 4xx/5xx: a
  generic error
- a translation request (schema `translation`, design §28) answers "EN: <text>" for each
  message, or the step's `translations` list
- a language-only request (schema `language`, design §29) answers the step's `language`
  (default en); on /v1/decisions a request with only the `language` question answers it
  with the step's `probability` (default 0.9)

On /v1/decisions the same shortcuts apply: `suitability` sets the chosen option's
probability (high 0.95, medium 0.6, low 0.3), `probability` sets it exactly, and `cost` is
reported as a string at provider_metadata.gateway.cost.

Request bodies are recorded, so tests can assert no customer names were sent.
"""

import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from tests.fakes.common import Fake, create_fake_app, error_status, is_object, raw_response

DEFAULT_OUTPUT = {"language": "en", "choice": "HANDOFF", "suitability": "low"}
BUDGET_ERROR = {"error": {"message": "Insufficient credits", "type": "insufficient_funds"}}
SERVER_ERROR = {"error": {"message": "Scripted error", "type": "server_error"}}
INVALID_BODY = {"error": {"message": "Body must be a JSON object", "type": "invalid_request_error"}}


def create_app() -> FastAPI:
    fake = Fake()
    app = create_fake_app("Fake AI Gateway", fake)

    @app.post("/v1/chat/completions")
    async def completions(request: Request):
        call, step = await fake.take_step(request)
        if status := error_status(step):
            body = BUDGET_ERROR if status == 402 else SERVER_ERROR
            return JSONResponse(body, status_code=status)
        if response := raw_response(step):
            return response
        if not is_object(call):
            return JSONResponse(INVALID_BODY, status_code=400)
        if "content" in step:
            content = step["content"]
        elif _schema(call["body"]) == "language":  # the language detector (design §29)
            content = json.dumps({"language": step.get("language", "en")})
        elif _schema(call["body"]) == "translation":
            # Translate first (design §28): "EN: <text>" per message, or the scripted list.
            texts = json.loads(call["body"]["messages"][-1]["content"])["messages"]
            content = json.dumps(
                {"translations": step.get("translations", [f"EN: {t}" for t in texts])}
            )
        else:
            content = json.dumps({k: step.get(k, v) for k, v in DEFAULT_OUTPUT.items()})
        tokens_in, tokens_out = step.get("tokens_in", 300), step.get("tokens_out", 20)
        usage = {
            "prompt_tokens": tokens_in,
            "completion_tokens": tokens_out,
            "total_tokens": tokens_in + tokens_out,
        }
        if "cost" in step:
            # ponytail: field name unverified; step 4 checks the real Gateway (design §24).
            usage["cost"] = step["cost"]
        return {
            "id": f"chatcmpl-fake-{len(fake.calls)}",
            "object": "chat.completion",
            "created": 0,
            "model": call["body"].get("model", "fake-model"),
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": usage,
        }

    def _schema(body: dict) -> str | None:
        return ((body.get("response_format") or {}).get("json_schema") or {}).get("name")

    @app.post("/v1/decisions")
    async def decisions(request: Request):
        call, step = await fake.take_step(request)
        if status := error_status(step):
            body = BUDGET_ERROR if status == 402 else SERVER_ERROR
            return JSONResponse(body, status_code=status)
        if response := raw_response(step):
            return response
        if not is_object(call):
            return JSONResponse(INVALID_BODY, status_code=400)
        out = {k: step.get(k, v) for k, v in DEFAULT_OUTPUT.items()}
        chosen = step.get("probability", PROBABILITY[out["suitability"]])

        def answer(name: str, value: str, p: float) -> dict:
            return {"type": "choice", "name": name, "choice": value,
                    "probabilities": [{"value": value, "probability": p}]}  # fmt: skip

        questions = [q.get("name") for q in call["body"].get("questions") or []]
        if questions == ["language"]:  # the language detector (design §29)
            answers = [answer("language", out["language"], step.get("probability", 0.9))]
        else:
            answers = [answer("choice", out["choice"], chosen),
                       answer("language", out["language"], 0.9)]  # fmt: skip
        body = {
            "model": call["body"].get("model", "fake-model"),
            "answers": answers,
            "usage": {
                "input_tokens": step.get("tokens_in", 300),
                "output_tokens": step.get("tokens_out", 20),
            },  # fmt: skip
            "provider_metadata": {"gateway": {}},
        }
        if "cost" in step:
            body["provider_metadata"]["gateway"]["cost"] = str(step["cost"])
        return body

    return app


PROBABILITY = {"high": 0.95, "medium": 0.6, "low": 0.3}
app = create_app()
