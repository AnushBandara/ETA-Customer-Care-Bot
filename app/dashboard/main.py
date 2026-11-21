"""The dashboard app: login and every staff screen (plans S13 and S14, design §16).

It runs separately from the webhook app, so the public path can never reach these routes.
Every route except /login, /healthz, and /static requires a session (`require`).
"""

import asyncio
from contextlib import asynccontextmanager, suppress
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util import CommandError as AlembicError
from fastapi import FastAPI, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import text
from sqlalchemy.exc import OperationalError, ProgrammingError

from app import logging as app_logging
from app.alerts import watchdog
from app.dashboard import (
    auth,
    conversations,
    csrf,
    live,
    messages_ui,
    overview,
    pages_ui,
    queue,
    reviews,
    settings_ui,
    spend,
    users,
)
from app.dashboard.auth import COOKIE, NotLoggedIn, RateLimited, Rep
from app.dashboard.templating import STATIC, Static, templates
from app.db.session import transaction


@asynccontextmanager
async def lifespan(_app: FastAPI):
    app_logging.configure()
    task = asyncio.create_task(watchdog.run())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.mount("/static", Static(directory=STATIC), name="static")
for module in (
    overview,
    queue,
    conversations,
    reviews,
    messages_ui,
    spend,
    pages_ui,
    settings_ui,
    users,
    live,
):
    app.include_router(module.router)


@app.exception_handler(NotLoggedIn)
def to_login(request: Request, _exc: NotLoggedIn) -> Response:
    if request.headers.get("hx-request"):
        return Response(status_code=200, headers={"HX-Redirect": "/login"})  # whole page
    return RedirectResponse("/login", status_code=303)


@app.get("/healthz")
def healthz() -> JSONResponse:
    """For the host's smoke check (design §16.2): the database answers and its schema suits
    this code. No session needed; Caddy answers 404 for it on the LAN."""
    try:
        with transaction() as session:
            current = session.scalar(text("SELECT version_num FROM alembic_version"))
    except OperationalError:
        return JSONResponse({"database": "unreachable"}, status_code=503)
    except ProgrammingError:  # no alembic_version table: never migrated
        current = None
    state = migration_state(current)
    body = {"database": "ok", "migrations": state}
    return JSONResponse(body, status_code=503 if state == "behind" else 200)


def migration_state(current: str | None) -> str:
    """`current` at this code's newest migration; `ahead` when the database has a newer
    release's migration, which happens after a rollback and is fine for one release
    (design §19.4); `behind` when migrations still have to run."""
    scripts = migration_scripts()
    if current == scripts.get_current_head():
        return "current"
    if current is None:
        return "behind"
    try:
        scripts.get_revision(current)
    except AlembicError:
        return "ahead"  # a revision this code does not know
    return "behind"


@lru_cache
def migration_scripts() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config(str(Path(__file__).parents[2] / "alembic.ini")))


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {"error": None})


@app.post("/login")
async def login(
    request: Request, email: Annotated[str, Form()] = "", password: Annotated[str, Form()] = ""
):
    if not csrf.same_origin(request):
        return Response("Cross-site login refused.", status_code=403)
    ip = request.client.host if request.client else "unknown"
    try:
        token = await run_in_threadpool(_login, email, password, ip)
    except RateLimited:
        return _login_error(request, "Too many attempts. Wait 15 minutes and try again.", 429)
    if token is None:
        return _login_error(request, "Wrong email or password.", 400)
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        COOKIE, token, max_age=int(auth.ABSOLUTE.total_seconds()), path="/",
        secure=True, httponly=True, samesite="strict",
    )  # fmt: skip
    return response


def _login(email: str, password: str, ip: str) -> str | None:
    with transaction() as session:
        return auth.login(session, email, password, ip)


def _login_error(request: Request, error: str, status: int) -> Response:
    return templates.TemplateResponse(request, "login.html", {"error": error}, status_code=status)


@app.post("/logout")
def logout(request: Request, _staff: Rep):
    with transaction() as session:
        auth.logout(session, request.cookies[COOKIE])
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    return response
