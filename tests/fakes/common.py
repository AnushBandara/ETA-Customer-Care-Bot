"""Shared parts of the fake services: a call log, scripted responses, and control routes.

A script step is a dict. Every fake understands these keys:

- `path`: apply only to requests whose path contains this text (default: any request)
- `delay`: seconds to wait before answering
- `timeout`: true holds the request for HANG_SECONDS, so the client times out
- `body` (with optional `status`, default 200): answer with exactly this
- `status` of 400 or more without a body: the fake's usual error body for that status

Each fake adds its own shortcuts (Meta error codes, model output, Telegram errors).
Steps are used once, in order.
"""

import asyncio
import json

from fastapi import Body, FastAPI, Request
from fastapi.responses import JSONResponse

HANG_SECONDS = 30.0  # clients in tests time out long before this


class Fake:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.calls: list[dict] = []
        self.script: list[dict] = []

    async def record(self, request: Request) -> dict:
        raw = await request.body()
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = raw.decode(errors="replace")
        call = {
            "method": request.method,
            "path": request.url.path,
            "query": dict(request.query_params),
            "headers": dict(request.headers),
            "body": body,
        }
        self.calls.append(call)
        return call

    def next_step(self, path: str) -> dict | None:
        for i, step in enumerate(self.script):
            if step.get("path") is None or step["path"] in path:
                return self.script.pop(i)
        return None

    async def take_step(self, request: Request) -> tuple[dict, dict]:
        """Record the request, then apply the next matching step's wait. Returns both."""
        call = await self.record(request)
        step = self.next_step(request.url.path) or {}
        if step.get("delay"):
            await asyncio.sleep(step["delay"])
        if step.get("timeout"):
            await asyncio.sleep(HANG_SECONDS)
        return call, step


def raw_response(step: dict) -> JSONResponse | None:
    """The step's exact body, if it has one. Status defaults to 200."""
    if "body" not in step:
        return None
    return JSONResponse(step["body"], status_code=step.get("status", 200))


def error_status(step: dict) -> int | None:
    """A status of 400 or more without a body. The fake builds its own error body for it."""
    status = step.get("status")
    if status is None or status < 400 or "body" in step:
        return None
    return status


def is_object(call: dict) -> bool:
    return isinstance(call["body"], dict)


def create_fake_app(title: str, fake: Fake) -> FastAPI:
    app = FastAPI(title=title, openapi_url=None)
    app.state.fake = fake

    # Async, like the fake endpoints, so every change to the shared lists runs on one loop.
    @app.post("/_script")
    async def add_script(steps: list[dict] | dict = Body(...)):  # noqa: B008
        fake.script.extend(steps if isinstance(steps, list) else [steps])
        return {"queued": len(fake.script)}

    @app.get("/_calls")
    async def calls():
        return fake.calls

    @app.post("/_reset")
    async def reset():
        fake.reset()
        return {"ok": True}

    return app
