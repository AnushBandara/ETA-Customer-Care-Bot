"""Shared parts of the fake services: a call log, scripted responses, and control routes.

A script step is a dict. Every fake understands these keys:

- `path`: apply only to requests whose path contains this text (default: any request)
- `delay`: seconds to wait before answering
- `timeout`: true holds the request for HANG_SECONDS, so the client times out
- `status` and `body`: answer with exactly this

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
    """The step's exact status and body, if it has a status."""
    if "status" not in step:
        return None
    return JSONResponse(step.get("body", {}), status_code=step["status"])


def create_fake_app(title: str, fake: Fake) -> FastAPI:
    app = FastAPI(title=title, openapi_url=None)
    app.state.fake = fake

    @app.post("/_script")
    def add_script(steps: list[dict] | dict = Body(...)):  # noqa: B008
        fake.script.extend(steps if isinstance(steps, list) else [steps])
        return {"queued": len(fake.script)}

    @app.get("/_calls")
    def calls():
        return fake.calls

    @app.post("/_reset")
    def reset():
        fake.reset()
        return {"ok": True}

    return app
