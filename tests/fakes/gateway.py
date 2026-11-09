"""Fake Vercel AI Gateway, OpenAI-compatible chat completions (design §10.1, §21.1).

Script shortcuts:
- `language`, `choice`, `suitability`: the model's JSON answer (defaults: en, HANDOFF, low)
- `content`: the raw message content instead, for malformed output
- `tokens_in`, `tokens_out`: usage counts
- `cost`: USD added as `usage.cost`
- `status` 402 without a body: a budget (insufficient credits) error

Request bodies are recorded, so tests can assert no customer names were sent.
"""

import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from tests.fakes.common import Fake, create_fake_app, raw_response

DEFAULT_OUTPUT = {"language": "en", "choice": "HANDOFF", "suitability": "low"}
BUDGET_ERROR = {"error": {"message": "Insufficient credits", "type": "insufficient_funds"}}


def create_app() -> FastAPI:
    fake = Fake()
    app = create_fake_app("Fake AI Gateway", fake)

    @app.post("/v1/chat/completions")
    async def completions(request: Request):
        call, step = await fake.take_step(request)
        if step.get("status") == 402 and "body" not in step:
            return JSONResponse(BUDGET_ERROR, status_code=402)
        if response := raw_response(step):
            return response
        if "content" in step:
            content = step["content"]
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
            "model": (call["body"] or {}).get("model", "fake-model"),
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": usage,
        }

    return app


app = create_app()
