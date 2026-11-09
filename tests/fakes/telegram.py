"""Fake Telegram Bot API, sendMessage only (design §17.5).

Script shortcuts: `status` of 400 or more without a body answers with a Telegram error. Optional
`description` and `retry_after` (for 429) fill it in.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from tests.fakes.common import Fake, create_fake_app, error_status, is_object, raw_response


def create_app() -> FastAPI:
    fake = Fake()
    app = create_fake_app("Fake Telegram Bot API", fake)

    @app.post("/bot{token}/sendMessage")
    async def send_message(token: str, request: Request):
        call, step = await fake.take_step(request)
        if status := error_status(step):
            error = {
                "ok": False,
                "error_code": status,
                "description": step.get("description", "Scripted error"),
            }
            if "retry_after" in step:
                error["parameters"] = {"retry_after": step["retry_after"]}
            return JSONResponse(error, status_code=status)
        if response := raw_response(step):
            return response
        if not is_object(call):
            invalid = {"ok": False, "error_code": 400, "description": "Bad Request: invalid body"}
            return JSONResponse(invalid, status_code=400)
        body = call["body"]
        return {
            "ok": True,
            "result": {
                "message_id": len(fake.calls),
                "chat": {"id": body.get("chat_id")},
                "text": body.get("text"),
            },
        }

    return app


app = create_app()
