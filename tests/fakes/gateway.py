"""Fake Vercel AI Gateway, OpenAI-compatible chat completions (design §10.1, §21.1).

Script shortcuts:
- `language`, `choice`, `suitability`: the model's JSON answer (defaults: en, HANDOFF, low)
- `content`: the raw message content instead, for malformed output
- `tokens_in`, `tokens_out`: usage counts
- `cost`: USD added as `usage.cost`
- `status` 402 without a body: a budget (insufficient credits) error; other 4xx/5xx: a
  generic error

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

    return app


app = create_app()
