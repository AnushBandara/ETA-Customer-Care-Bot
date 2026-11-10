"""The public webhook app: only GET and POST /webhooks/meta (design §7.1, MSG-01, MSG-02).

No Graph API or model calls happen here [REL-03]. Events are committed before the 200.
"""

import hmac
import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool

from app import logging as app_logging
from app.config import get_settings
from app.intake.ingest import ingest_batch
from app.meta.parse import to_events
from app.meta.signature import verify

log = logging.getLogger(__name__)

PATH = "/webhooks/meta"
# Design §7.1 said 256 KB. Meta resends a rejected batch unchanged, so a limit that is too
# low loses events for good; 1 MB still bounds memory (design §24).
MAX_BODY = 1024 * 1024


@asynccontextmanager
async def lifespan(_app: FastAPI):
    app_logging.configure()
    yield


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


@app.get(PATH)
def challenge(request: Request) -> Response:
    """Meta's subscription check: echo hub.challenge when the verify token matches."""
    params = request.query_params
    token = get_settings().meta_verify_token
    expected = token.get_secret_value().encode() if token else b""
    given = params.get("hub.verify_token", "").encode()
    if params.get("hub.mode") == "subscribe" and expected and hmac.compare_digest(given, expected):
        return Response(params.get("hub.challenge", ""), media_type="text/plain")
    return Response(status_code=403)


@app.post(PATH)
async def receive(request: Request) -> Response:
    raw = await _read_limited(request)
    if raw is None:
        log.warning("webhook body over %s bytes rejected", MAX_BODY)
        return Response(status_code=413)
    settings = get_settings()
    secret = settings.meta_app_secret.get_secret_value() if settings.meta_app_secret else ""
    if not verify(raw, request.headers.get("x-hub-signature-256"), secret):
        return Response(status_code=401)  # nothing saved (MSG-01)
    try:
        events = to_events(
            json.loads(raw),
            settings.meta_page_id,
            settings.meta_app_id,
            settings.ignored_echo_app_ids,
        )
    except ValueError:  # bad JSON (JSONDecodeError is a ValueError) or not a Page body
        return Response(status_code=400)
    # Sync database work in a thread. Jobs are published after each commit; a Redis failure
    # is logged and the sweeper republishes them (design §8.4).
    if not await run_in_threadpool(ingest_batch, events):
        return Response(status_code=503)  # Meta retries; saved events are deduplicated
    return Response(status_code=200)


async def _read_limited(request: Request) -> bytes | None:
    """The body, or None if it is over MAX_BODY. Checks Content-Length before reading."""
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > MAX_BODY:
        return None
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            return None
    return bytes(body)
