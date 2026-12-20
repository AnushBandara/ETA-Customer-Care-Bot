"""Pages and languages (design §26.7, PAGE-01 to PAGE-04, LANG-04): connect a Page with its
token, change its languages and where the AI may choose, replace its token, pause, resume,
or remove it, set up its labels and menu, and keep the shared language list. Everyone sees
it; only admins change it. The header's Page switcher posts here too."""

from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select

from app.budget.blockers import CannotResolve, active_blockers
from app.dashboard.auth import Admin, Rep, Staff
from app.dashboard.common import PAGE_COOKIE, audit, back, page, safe_next
from app.db.models.eval import EvalRun
from app.db.models.messages import Message
from app.db.models.pages import Language, Page, PageLabel, TelegramConnection
from app.db.session import transaction
from app.evaluation import detect_eval
from app.fbweb import commands as fbweb
from app.fbweb import is_fbweb_page, uses_graph
from app.pages import (
    DETECTORS,
    PageError,
    add_language,
    add_page,
    page_languages,
    pause,
    remove_page,
    replace_token,
    resume,
    set_ice_breakers,
    setup_page,
    translation_tested,
    unsubscribe_quietly,
    update_language,
    update_page,
)
from app.routing.language import SCRIPTS
from app.telegram import connections
from app.telegram.parse import is_telegram_page
from app.tools.messenger_profile import MAX_ICE_BREAKERS

router = APIRouter()
COOKIE_DAYS = 365


@router.post("/page-filter")
def page_filter(staff: Rep, page_id: Annotated[str, Form()] = "",
                next: Annotated[str, Form()] = "/"):  # fmt: skip
    """Remember which Page the lists show, in this browser only."""
    response = RedirectResponse(safe_next(next, "/"), status_code=303)
    if page_id:
        response.set_cookie(PAGE_COOKIE, page_id, max_age=COOKIE_DAYS * 86400, httponly=True,
                            secure=True, samesite="strict")  # fmt: skip
    else:
        response.delete_cookie(PAGE_COOKIE, secure=True, httponly=True, samesite="strict")
    return response


def _languages(session) -> list[Language]:
    return list(session.scalars(select(Language).order_by(Language.builtin.desc(), Language.code)))


def _list_view(session) -> dict:
    pages = list(session.scalars(select(Page).order_by(Page.status, Page.name)))
    mapped = dict(
        session.execute(select(PageLabel.page_id, func.count()).group_by(PageLabel.page_id)).all()
    )
    tested = dict(
        session.execute(
            select(EvalRun.page, func.max(EvalRun.finished_at))
            .where(EvalRun.route == "rules+model", EvalRun.finished_at.is_not(None))
            .group_by(EvalRun.page)
        ).all()
    )
    paused = {b.page_id for b in active_blockers(session) if b.kind == "MANUAL_PAUSE"}
    # Telegram accounts that connected the customer bot and wait for an admin (§32.9).
    waiting = list(
        session.scalars(
            select(TelegramConnection)
            .where(  # a turned-off connection is dead: reconnecting makes a new one
                TelegramConnection.status.in_(("waiting", "ignored")),
                TelegramConnection.is_enabled.is_(True),
            )
            .order_by(TelegramConnection.status.desc(), TelegramConnection.updated_at.desc())
        )
    )
    return {"pages": pages, "mapped": mapped, "tested": tested, "paused": paused,
            "languages": _languages(session), "scripts": SCRIPTS, "waiting": waiting}  # fmt: skip


def _pages_page(request: Request, staff: Staff, notice=None, error=None, status=200):
    with transaction() as session:
        view = _list_view(session)
    return page(request, "pages.html", staff, status, notice=notice, error=error, **view)


@router.get("/pages", response_class=HTMLResponse)
def pages_page(request: Request, staff: Rep):
    return _pages_page(request, staff)


@router.post("/pages")
def connect_page(request: Request, staff: Admin, token: Annotated[str, Form()] = "",
                 name: Annotated[str, Form()] = ""):  # fmt: skip
    """Check the token with Meta, subscribe the app, save the Page, then set up its labels
    and menu (PAGE-01). The token is never shown again."""
    try:
        page_id = add_page(token, staff.id, name.strip() or None)
    except PageError as exc:
        return _pages_page(request, staff, error=str(exc), status=400)
    problems = setup_page(page_id)
    notice = "The Page is connected. It stays quiet until you set its monthly cap on Spend."
    return _page_view(request, page_id, staff, notice=" ".join([notice, *problems]))


@router.post("/pages/browser")
def add_browser_page(request: Request, staff: Admin, page_id: Annotated[str, Form()] = "",
                     name: Annotated[str, Form()] = ""):  # fmt: skip
    try:
        with transaction() as session:
            new_id = fbweb.add_browser_page(session, page_id, name, staff.id)
    except PageError as exc:
        return _pages_page(request, staff, error=str(exc), status=400)
    notice = ("Added. Start the browser program on the computer with Chrome, set this Page's "
              "monthly cap on Spend, then turn the browser on (Test) below.")  # fmt: skip
    return _page_view(request, new_id, staff, notice=notice)


def _page_view(request, page_id: str, staff, notice=None, error=None, status=200):
    with transaction() as session:
        found = session.get(Page, page_id)
        if found is None:
            raise HTTPException(404, "No such Page.")
        keys = session.scalars(
            select(Message.key)
            .where(Message.page_id == page_id, Message.status == "enabled")
            .order_by(Message.key)
        ).all()
        own = [lang.code for lang in page_languages(session, found)]
        mapped = session.scalar(
            select(func.count()).select_from(PageLabel).where(PageLabel.page_id == page_id)
        )
        paused = any(
            b.kind == "MANUAL_PAUSE" and b.page_id == page_id for b in active_blockers(session)
        )
        languages = _languages(session)
        tested = translation_tested(session, page_id)
        baseline = translation_tested(session, page_id, translate=False)
        detection = detect_eval.latest(session, page_id)
        connection = session.scalar(
            select(TelegramConnection).where(
                TelegramConnection.page_id == page_id, TelegramConnection.status == "approved"
            )
        )
        if connection is not None:
            session.expunge(connection)
        browser = _browser_view(session, found) if is_fbweb_page(page_id) else None
        session.expunge(found)
    return page(request, "page.html", staff, status, p=found, languages=languages, own=own,
                keys=keys, mapped=mapped, paused=paused, notice=notice, error=error,
                max_ice_breakers=MAX_ICE_BREAKERS, tested=tested,
                baseline=baseline, detectors=DETECTORS, detection=detection,
                telegram=is_telegram_page(page_id), connection=connection,
                browser=browser)  # fmt: skip


def _browser_view(session, found: Page) -> dict:
    """The start check, the bridge's state, and the delays (plan §4.4, §7.4)."""
    state = found.fbweb_state or {}
    test = fbweb.last_test(session, found.id)
    ready = fbweb.bridge_ready(session, found)
    return {
        "state": state,
        "reported_at": _when(state.get("at")),
        "inbox_at": _when(state.get("inbox_at")),
        "ready": ready,
        "chats": [{**c, "when": _when(c.get("at"))} for c in state.get("chats", [])],
        "test": test and {"status": test.status, "result": test.result or {},
                          "at": test.finished_at or test.created_at},
        "can_start": found.fbweb_test_ok_at is not None and ready,
        "sends": fbweb.sends_last_hour(session, found.id),
        "delays": fbweb.delays(found),
        "defaults": fbweb.DEFAULT_DELAYS,
        "blockers": [b.kind for b in active_blockers(session)
                     if b.page_id == found.id and b.kind.startswith("WEB_")],
    }  # fmt: skip


def _when(value) -> datetime | None:
    """A time the bridge reported: ISO text, or Unix seconds for a chat row."""
    try:
        if isinstance(value, int | float):
            return datetime.fromtimestamp(value, UTC)
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError, OverflowError):
        return None


@router.get("/pages/{page_id}", response_class=HTMLResponse)
def page_page(request: Request, page_id: str, staff: Rep, done: str = ""):
    return _page_view(request, page_id, staff, notice=BROWSER_DONE.get(done))


def _act(request, page_id, staff, action, done: str):
    try:
        with transaction() as session:
            action(session)
    except (PageError, CannotResolve) as exc:
        return _page_view(request, page_id, staff, error=str(exc), status=400)
    return _page_view(request, page_id, staff, notice=done)


@router.post("/pages/{page_id}")
async def change_page(request: Request, page_id: str, staff: Admin):
    form = await request.form()

    def action(session):
        update_page(
            session, page_id, staff.id,
            name=str(form.get("name", "")),
            languages=[str(c) for c in form.getlist("languages")],
            model_languages=[str(c) for c in form.getlist("model_languages")],
            translate_languages=[str(c) for c in form.getlist("translate_languages")],
            language_detector=str(form.get("language_detector", "")) or None,
            default_language=str(form.get("default_language", "")) or None,
            human_label=str(form.get("human_label", "")),
            start_message_key=str(form.get("start_message_key", "")),
        )  # fmt: skip

    done = "Saved. Set up the menu again if the languages changed."
    return await run_in_threadpool(_act, request, page_id, staff, action, done)


@router.post("/pages/{page_id}/ice-breakers")
async def change_ice_breakers(request: Request, page_id: str, staff: Admin):
    form = await request.form()
    breakers = [
        {"question": str(form.get(f"ib{i}.question", "")).strip(),
         "payload": str(form.get(f"ib{i}.payload", "")).strip()}
        for i in range(MAX_ICE_BREAKERS)
    ]  # fmt: skip
    breakers = [b for b in breakers if b["question"] or b["payload"]]

    def action(session):
        set_ice_breakers(session, page_id, breakers, staff.id)

    done = "Saved. Set up the menu again to show them."
    return await run_in_threadpool(_act, request, page_id, staff, action, done)


@router.post("/pages/{page_id}/token")
def change_token(request: Request, page_id: str, staff: Admin,
                 token: Annotated[str, Form()] = ""):  # fmt: skip
    try:
        replace_token(page_id, token, staff.id)
    except PageError as exc:
        return _page_view(request, page_id, staff, error=str(exc), status=400)
    return _page_view(request, page_id, staff, notice="The new token is saved.")


@router.post("/pages/{page_id}/pause")
def pause_page(request: Request, page_id: str, staff: Admin):
    def action(session):
        pause(session, page_id, staff.id)

    return _act(request, page_id, staff, action, "Paused. Customers of this Page go to staff.")


@router.post("/pages/{page_id}/resume")
def resume_page(request: Request, page_id: str, staff: Admin):
    def action(session):
        resume(session, page_id, staff.id)

    return _act(request, page_id, staff, action, "Resumed for new messages.")


@router.post("/pages/{page_id}/setup")
def setup(request: Request, page_id: str, staff: Admin):
    """Set up the Page's labels and push its menu again (after a fix or a change)."""
    with transaction() as session:
        found = session.get(Page, page_id)
        if found is None or found.status != "active" or not uses_graph(page_id):
            raise HTTPException(404, "No such connected Facebook Page.")
    problems = setup_page(page_id)
    with transaction() as session:
        audit(session, staff.id, "page_setup", "page", page_id, {"problems": len(problems)})
    if problems:
        return _page_view(request, page_id, staff, error=" ".join(problems), status=400)
    return _page_view(request, page_id, staff, notice="Labels and the menu are set up.")


@router.post("/pages/{page_id}/remove")
def remove(request: Request, page_id: str, staff: Admin,
           confirm: Annotated[str, Form()] = ""):  # fmt: skip
    """Stop the Page for good (PAGE-04). The admin types the Page ID to confirm."""
    if confirm.strip() != page_id:
        return _page_view(request, page_id, staff, status=400,
                          error="Type the Page ID to confirm the removal.")  # fmt: skip
    with transaction() as session:
        found = session.get(Page, page_id)
        connected = found is not None and found.status == "active"
    if connected and uses_graph(page_id):
        unsubscribe_quietly(page_id)  # while the token is still there
    try:
        with transaction() as session:
            remove_page(session, page_id, staff.id)
    except PageError as exc:
        return _page_view(request, page_id, staff, error=str(exc), status=400)
    return back("/pages", "/pages")


@router.post("/telegram/connections/{connection_id}/approve")
def approve_connection(request: Request, connection_id: str, staff: Admin):
    """Answer this Telegram account's customers (§32.8). Its Page stays quiet until a cap."""
    try:
        with transaction() as session:
            page_id = connections.approve(session, connection_id, staff.id)
    except PageError as exc:
        return _pages_page(request, staff, error=str(exc), status=400)
    notice = "Approved. The account stays quiet until you set its monthly cap on Spend."
    return _page_view(request, page_id, staff, notice=notice)


@router.post("/telegram/connections/{connection_id}/ignore")
def ignore_connection(request: Request, connection_id: str, staff: Admin):
    try:
        with transaction() as session:
            connections.ignore(session, connection_id, staff.id)
    except PageError as exc:
        return _pages_page(request, staff, error=str(exc), status=400)
    return _pages_page(request, staff, notice="Ignored. Its messages are not saved.")


@router.post("/languages")
def new_language(request: Request, staff: Admin, code: Annotated[str, Form()] = "",
                 name: Annotated[str, Form()] = "", menu_label: Annotated[str, Form()] = "",
                 script: Annotated[str, Form()] = ""):  # fmt: skip
    try:
        with transaction() as session:
            add_language(session, code, name, menu_label, script, staff.id)
    except PageError as exc:
        return _pages_page(request, staff, error=str(exc), status=400)
    return _pages_page(request, staff, notice="Language added. Add it to a Page to use it.")


@router.post("/languages/{code}")
def change_language(request: Request, code: str, staff: Admin,
                    name: Annotated[str, Form()] = "", menu_label: Annotated[str, Form()] = "",
                    script: Annotated[str, Form()] = ""):  # fmt: skip
    try:
        with transaction() as session:
            update_language(session, code, name, menu_label, script, staff.id)
    except PageError as exc:
        return _pages_page(request, staff, error=str(exc), status=400)
    return _pages_page(request, staff, notice="Saved. Set up each Page's menu to show it.")


# ---- Facebook by browser (design §33, plan §4.4, §7.4) -----------------------------------


def _browser_act(request, page_id, staff, action, done: str):
    """Do it, then send the browser to the Page screen (303), so a reload does not press the
    button again (a reload once sent the test reply again)."""
    try:
        with transaction() as session:
            action(session)
    except fbweb.FbwebError as exc:
        return _page_view(request, page_id, staff, error=str(exc), status=400)
    return RedirectResponse(f"/pages/{quote(page_id, safe=':')}?done={done}", status_code=303)


BROWSER_DONE = {
    "off": "The browser is off. It reads and sends nothing; staff answer by hand.",
    "test": "Test mode: only the test chat is read and answered.",
    "live": "Full automation is on for every chat.",
    "chat": "Test chat saved.",
    "sent": "Test reply queued. Reload in a few seconds to see the result, then check the phone.",
    "waits": "Saved. The browser uses them within 30 s.",
    "reset": "Back to the default waits.",
}


@router.post("/pages/{page_id}/browser/mode")
def browser_mode(request: Request, page_id: str, staff: Admin,
                 mode: Annotated[str, Form()] = ""):  # fmt: skip
    def action(session):
        fbweb.set_mode(session, page_id, mode, staff.id)

    return _browser_act(request, page_id, staff, action, mode)


@router.post("/pages/{page_id}/browser/test-chat")
def browser_test_chat(request: Request, page_id: str, staff: Admin,
                      psid: Annotated[str, Form()] = ""):  # fmt: skip
    def action(session):
        fbweb.choose_test_chat(session, page_id, psid, staff.id)

    return _browser_act(request, page_id, staff, action, "chat")


@router.post("/pages/{page_id}/browser/test")
def browser_test(request: Request, page_id: str, staff: Admin,
                 text: Annotated[str, Form()] = ""):  # fmt: skip
    def action(session):
        fbweb.send_test(session, page_id, text, staff.id)

    return _browser_act(request, page_id, staff, action, "sent")


@router.post("/pages/{page_id}/browser/delays")
async def browser_delays(request: Request, page_id: str, staff: Admin):
    form = await request.form()
    reset = form.get("reset") is not None
    try:
        ranges = {} if reset else {
            key: [float(form.get(f"{key}.from", "")), float(form.get(f"{key}.to", ""))]
            for key in fbweb.DEFAULT_DELAYS
        }  # fmt: skip
    except ValueError:
        return _page_view(request, page_id, staff, status=400,
                          error="Each wait needs two numbers of seconds.")  # fmt: skip

    def action(session):
        fbweb.save_delays(session, page_id, ranges, staff.id)

    done = "reset" if reset else "waits"
    return await run_in_threadpool(_browser_act, request, page_id, staff, action, done)
