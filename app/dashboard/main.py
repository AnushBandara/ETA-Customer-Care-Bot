"""The dashboard app: login and every staff screen (plans S13 and S14, design §16).

It runs separately from the webhook app, so the public path can never reach these routes.
Every route except /login and /static requires a session (`require`).
"""

import asyncio
from contextlib import asynccontextmanager, suppress
from typing import Annotated

from fastapi import FastAPI, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from app import logging as app_logging
from app.alerts import watchdog
from app.dashboard import (
    auth,
    conversations,
    csrf,
    messages_ui,
    overview,
    queue,
    reviews,
    settings_ui,
    spend,
    users,
)
from app.dashboard.auth import COOKIE, NotLoggedIn, RateLimited, Rep
from app.dashboard.templating import STATIC, templates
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
app.mount("/static", StaticFiles(directory=STATIC), name="static")
for module in (overview, queue, conversations, reviews, messages_ui, spend, settings_ui, users):
    app.include_router(module.router)


@app.exception_handler(NotLoggedIn)
def to_login(request: Request, _exc: NotLoggedIn) -> Response:
    if request.headers.get("hx-request"):
        return Response(status_code=200, headers={"HX-Redirect": "/login"})  # whole page
    return RedirectResponse("/login", status_code=303)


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
