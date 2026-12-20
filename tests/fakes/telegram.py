"""Fake Telegram Bot API: alerts and the customer bot (design §17.5, §32.12).

Send methods answer like Telegram: a new message id, and for a file a `file_id` (the one
given, or a new one for an upload). Multipart uploads are recorded as their form fields, with
each file as `{"filename", "size"}`.

Script shortcuts: `status` of 400 or more without a body answers with a Telegram error. Optional
`description` and `retry_after` (for 429) fill it in.
"""

import itertools

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile

from tests.fakes.common import Fake, create_fake_app, error_status, is_object, raw_response

# Method: the field that carries its file (None for text).
SEND = {
    "sendMessage": None,
    "sendPhoto": "photo",
    "sendVideo": "video",
    "sendVoice": "voice",
    "sendAudio": "audio",
    "sendAnimation": "animation",
}
OTHER = {"readBusinessMessage", "setWebhook", "answerCallbackQuery", "deleteWebhook"}
WEBHOOK_INFO = {"url": "", "has_custom_certificate": False, "pending_update_count": 0}
_file_ids = itertools.count(1)


def create_app() -> FastAPI:
    fake = Fake()
    app = create_fake_app("Fake Telegram Bot API", fake)

    @app.post("/bot{token}/{method}")
    async def call(token: str, method: str, request: Request):
        if method not in SEND and method not in OTHER and method != "getWebhookInfo":
            raise HTTPException(404)
        record, step = await fake.take_step(request)
        if request.headers.get("content-type", "").startswith("multipart/"):
            record["body"] = await _form(request)
        if status := error_status(step):
            return _error(status, step)
        if response := raw_response(step):
            return response
        if not is_object(record):
            return _error(400, {"description": "Bad Request: invalid body"})
        body = record["body"]
        if method == "getWebhookInfo":
            return {"ok": True, "result": WEBHOOK_INFO}
        if method in OTHER:
            return {"ok": True, "result": True}
        result = {"message_id": len(fake.calls), "chat": {"id": body.get("chat_id")}}
        if (field := SEND[method]) is None:
            result["text"] = body.get("text")
        else:
            given = body.get(field)
            file_id = given if isinstance(given, str) else f"file-{next(_file_ids)}"
            result[field] = [{"file_id": file_id}] if field == "photo" else {"file_id": file_id}
        return {"ok": True, "result": result}

    return app


def _error(status: int, step: dict) -> JSONResponse:
    error = {
        "ok": False,
        "error_code": status,
        "description": step.get("description", "Scripted error"),
    }
    if "retry_after" in step:
        error["parameters"] = {"retry_after": step["retry_after"]}
    return JSONResponse(error, status_code=status)


async def _form(request: Request) -> dict:
    fields = {}
    for key, value in (await request.form()).multi_items():
        if isinstance(value, UploadFile):
            fields[key] = {"filename": value.filename, "size": len(await value.read())}
        else:
            fields[key] = value
    return fields


app = create_app()
