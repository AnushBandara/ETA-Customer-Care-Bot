"""The public webhook app: GET and POST /webhooks/meta (design §7.1, MSG-01, MSG-02),
POST /webhooks/telegram (design §32.5, TG-01), and the browser bridge's /webhooks/fbweb/
(design §33, WEB-02).

No Graph API or model calls happen here [REL-03]. Events are committed before the 200.
"""

import hmac
import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from app import logging as app_logging
from app.config import get_settings
from app.fbweb.routes import router as fbweb_router
from app.intake.ingest import ingest_batch
from app.meta.parse import to_events
from app.meta.signature import verify
from app.pages import connected_ids
from app.telegram.connections import approved_connections, save_connection
from app.telegram.parse import parse_update, to_event

log = logging.getLogger(__name__)

PATH = "/webhooks/meta"
TELEGRAM_PATH = "/webhooks/telegram"
# Design §7.1 said 256 KB. Meta resends a rejected batch unchanged, so a limit that is too
# low loses events for good; 1 MB still bounds memory (design §24).
MAX_BODY = 1024 * 1024


@asynccontextmanager
async def lifespan(_app: FastAPI):
    app_logging.configure()
    yield


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.include_router(fbweb_router)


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
        body = json.loads(raw)
    except ValueError:  # JSONDecodeError is a ValueError
        return Response(status_code=400)
    # The Page list is read from the database, so it runs in a thread like the ingest.
    entries = body.get("entry") if isinstance(body, dict) else None
    named = (
        [e.get("id") for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
    )
    try:
        page_ids = await run_in_threadpool(connected_ids, [str(n) for n in named if n])
    except Exception:  # database unreachable: Meta retries (MSG-02)
        log.warning("webhook could not read the Page list")
        return Response(status_code=503)
    try:
        events = to_events(body, page_ids, settings.meta_app_id, settings.ignored_echo_app_ids)
    except ValueError:  # not a Page body
        return Response(status_code=400)
    # Sync database work in a thread. Jobs are published after each commit; a Redis failure
    # is logged and the sweeper republishes them (design §8.4).
    if not await run_in_threadpool(ingest_batch, events):
        return Response(status_code=503)  # Meta retries; saved events are deduplicated
    return Response(status_code=200)


@app.post(TELEGRAM_PATH)
async def receive_telegram(request: Request) -> Response:
    """One Telegram update. Telegram resends it until it gets a 2xx (design §32.5)."""
    settings = get_settings()
    if not settings.telegram_customer_on:
        return Response(status_code=404)  # no customer bot configured
    raw = await _read_limited(request)
    if raw is None:
        log.warning("telegram webhook body over %s bytes rejected", MAX_BODY)
        return Response(status_code=413)
    secret = settings.telegram_webhook_secret.get_secret_value().encode()
    given = request.headers.get("x-telegram-bot-api-secret-token", "").encode()
    if not hmac.compare_digest(given, secret):
        return Response(status_code=401)  # nothing saved
    try:
        update = parse_update(json.loads(raw))
    except ValueError:  # authentic but not understood: a retry would fail the same way
        log.warning("telegram webhook skipped an update it cannot read")
        return Response(status_code=200)
    if update.business_connection is not None:
        try:
            await run_in_threadpool(save_connection, update.business_connection)
        except Exception:
            log.warning("telegram webhook could not save a connection")
            return Response(status_code=503)
        return Response(status_code=200)
    if update.connection_id is None:
        return Response(status_code=200)  # edits, deletions, and anything else (§32.5 step 7)
    try:
        approved = await run_in_threadpool(approved_connections, [update.connection_id])
    except Exception:
        log.warning("telegram webhook could not read the connection list")
        return Response(status_code=503)
    event = to_event(update, approved)
    if event is None:
        return Response(status_code=200)
    if not await run_in_threadpool(ingest_batch, [event]):
        return Response(status_code=503)
    if update.callback_query is not None:  # Telegram runs this for us: no outbound call here
        answer = {"method": "answerCallbackQuery", "callback_query_id": update.callback_query.id}
        return JSONResponse(answer)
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
