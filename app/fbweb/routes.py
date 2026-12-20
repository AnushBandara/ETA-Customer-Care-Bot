"""The bridge's endpoints on the webhook app (design §33, plan §7.2). Every call carries
`X-Fbweb-Secret`; without FBWEB_SECRET set they all answer 404 and nothing runs."""

import hmac
import logging
import re

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy import select

from app.config import get_settings
from app.db.models.media import MediaFile
from app.db.models.pages import FbwebCommand
from app.db.session import transaction
from app.fbweb import commands
from app.fbweb.events import ChatRead, to_events
from app.intake.ingest import ingest_batch

log = logging.getLogger(__name__)

PREFIX = "/webhooks/fbweb/{page}"
PAGE_RE = re.compile(r"\d{1,30}")  # a Facebook Page id
MAX_BODY = 1024 * 1024

router = APIRouter()


def _refused(request: Request, page: str) -> Response | None:
    """404 when the bridge is off or the Page id is not one; 401 for a wrong secret."""
    settings = get_settings()
    if not settings.fbweb_on or not PAGE_RE.fullmatch(page):
        return Response(status_code=404)
    secret = settings.fbweb_secret.get_secret_value().encode()
    given = request.headers.get("x-fbweb-secret", "").encode()
    if not hmac.compare_digest(given, secret):
        return Response(status_code=401)
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > MAX_BODY:
        return Response(status_code=413)
    return None


@router.post(PREFIX + "/events")
async def events(request: Request, page: str) -> Response:
    """New bubbles of one chat. Saved only for the chats the mode allows (WEB-03)."""
    if (refused := _refused(request, page)) is not None:
        return refused
    try:
        chat = ChatRead.model_validate_json(await request.body())
    except ValidationError:
        log.warning("fbweb events: a body it cannot read")
        return Response(status_code=400)
    page_id = commands.page_id_of(page)
    try:
        wanted = await run_in_threadpool(_wanted, page_id, chat.psid)
    except Exception:
        log.warning("fbweb events: database unavailable")
        return Response(status_code=503)
    if not wanted:
        return JSONResponse({"saved": False})
    if not await run_in_threadpool(ingest_batch, to_events(page_id, chat)):
        return Response(status_code=503)  # the bridge sends them again; duplicates are dropped
    return JSONResponse({"saved": True})


@router.post(PREFIX + "/commands/next")
async def next_command(request: Request, page: str) -> Response:
    if (refused := _refused(request, page)) is not None:
        return refused
    try:
        answer = await run_in_threadpool(commands.claim_next, commands.page_id_of(page))
    except Exception:
        log.warning("fbweb commands: database unavailable")
        return Response(status_code=503)
    return JSONResponse(answer)


@router.post(PREFIX + "/commands/{command_id}/result")
async def command_result(request: Request, page: str, command_id: int) -> Response:
    if (refused := _refused(request, page)) is not None:
        return refused
    try:
        result = await request.json()
    except ValueError:
        return Response(status_code=400)
    if not isinstance(result, dict):
        return Response(status_code=400)
    saved = await run_in_threadpool(
        commands.save_result, commands.page_id_of(page), command_id, result
    )
    return Response(status_code=200 if saved else 409)


@router.get(PREFIX + "/media/{command_id}")
async def media(request: Request, page: str, command_id: int) -> Response:
    """The file of a send_file command the bridge is running, and nothing else."""
    if (refused := _refused(request, page)) is not None:
        return refused
    found = await run_in_threadpool(_media, commands.page_id_of(page), command_id)
    if found is None:
        return Response(status_code=404)
    content_type, content = found
    return Response(content, media_type=content_type)


@router.post(PREFIX + "/heartbeat")
async def heartbeat(request: Request, page: str) -> Response:
    if (refused := _refused(request, page)) is not None:
        return refused
    try:
        report = await request.json()
    except ValueError:
        return Response(status_code=400)
    if not isinstance(report, dict):
        return Response(status_code=400)
    answer = await run_in_threadpool(commands.heartbeat, commands.page_id_of(page), report)
    if answer is None:
        return Response(status_code=404)  # not a browser Page in use
    return JSONResponse(answer)


def _wanted(page_id: str, psid: str) -> bool:
    with transaction() as session:
        return commands.wanted(session, page_id, psid)


def _media(page_id: str, command_id: int) -> tuple[str, bytes] | None:
    with transaction() as session:
        command = session.get(FbwebCommand, command_id)
        if (
            command is None
            or command.page_id != page_id
            or command.kind != "send_file"
            or command.status != "running"
        ):
            return None
        row = session.execute(
            select(MediaFile.content_type, MediaFile.content).where(
                MediaFile.id == command.payload.get("media_id")
            )
        ).one_or_none()
        return None if row is None else (row.content_type, row.content)
