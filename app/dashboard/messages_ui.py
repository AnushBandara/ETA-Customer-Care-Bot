"""Predefined messages: list, editor, preview, enable and disable, history, and copy to
another Page (MSG-CAT-01, MSG-CAT-02, design §26.7). Admins change; reps view. All rules live
in app.messages, so the editor, the YAML import, and the live checks always agree. A message
belongs to one Page, and its editor offers that Page's languages."""

import difflib
import json
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from app.dashboard.auth import Admin, Rep
from app.dashboard.common import audit, chosen_page_id, page, page_names, scope_ids
from app.db.models.decisions import OutboundMessage, ReviewItem
from app.db.models.messages import AllowedLinkDomain, Message, MessageVersion
from app.db.models.pages import Page
from app.db.models.users import User
from app.db.session import transaction
from app.messages import versions
from app.messages.render import NoVariant, render
from app.messages.validate import validate_version
from app.pages import active_pages
from app.tools import messages_csv

BLANK_ROWS = 3  # empty button and trigger rows the editor offers
SAMPLE_NAME = "Nimal"  # preview only

router = APIRouter()


def form_data(form, languages: tuple[str, ...]) -> dict[str, Any]:
    """The editor form in the shape save_version takes, for a Page with these languages. Odd
    values are passed on as they are, so the validator names the problem."""

    def text(name: str) -> str:
        return str(form.get(name, "")).replace("\r\n", "\n")

    data: dict[str, Any] = {
        "name": text("name"),
        "description": text("description"),
        "model_available": form.get("model_available") == "on",
        "link_message": form.get("link_message") == "on",
        "variants": {},
        "buttons": [],
        "triggers": [],
    }
    for lang in languages:
        body, no_name = text(f"v.{lang}.text").strip(), text(f"v.{lang}.text_no_name").strip()
        if body or no_name:
            data["variants"][lang] = {"text": body}
            if no_name:
                data["variants"][lang]["text_no_name"] = no_name
    for i in range(_rows(form, "button_rows")):
        button = {
            "button_id": text(f"b{i}.button_id").strip(),
            "target_key": text(f"b{i}.target_key").strip(),
            "labels": {lang: text(f"b{i}.label.{lang}").strip() for lang in languages},
        }
        if button["button_id"] or button["target_key"] or any(button["labels"].values()):
            data["buttons"].append(button)
    for i in range(_rows(form, "trigger_rows")):
        phrase = text(f"t{i}.phrase").strip()
        if not phrase:
            continue
        window = text(f"t{i}.window_min").strip()
        data["triggers"].append(
            {
                "phrase": phrase,
                "language": text(f"t{i}.language").strip() or None,
                "after_key": text(f"t{i}.after_key").strip() or None,
                "window_min": int(window)
                if window.isdecimal() and len(window) < 10
                else (window or None),
            }
        )
    return data


def _rows(form, name: str) -> int:
    try:
        return min(max(int(form.get(name, 0)), 0), 100)
    except ValueError:
        return 0


def version_data(version: MessageVersion) -> dict[str, Any]:
    return {
        "description": version.description, "link_message": version.link_message,
        "variants": version.variants, "buttons": version.buttons, "triggers": version.triggers,
    }  # fmt: skip


def _message(session, message_id: int) -> Message:
    message = session.get(Message, message_id)
    if message is None:
        raise HTTPException(404, "No such message.")
    return message


def _languages(session, page_id: str) -> tuple[str, ...]:
    return versions.load_catalog(session, page_id).languages


def _connected(session, page_id: str) -> Page:
    found = session.get(Page, page_id or "")
    if found is None or found.status != "active":
        raise versions.InvalidMessage(["Choose a connected Page."])
    return found


def working_page(session, request: Request, asked: str = "") -> str | None:
    """The Page to add, import, or export messages for: the one asked for, else the header's
    choice, else the only connected Page."""
    pages = [p.id for p in active_pages(session)]
    for candidate in (asked, chosen_page_id(request)):
        if candidate in pages:
            return candidate
    return pages[0] if len(pages) == 1 else None


def _editor(request, staff, message, data, errors=(), status=200):
    with transaction() as session:
        keys = session.scalars(
            select(Message.key)
            .where(Message.page_id == message.page_id, Message.status != "archived")
            .order_by(Message.key)
        ).all()
        domains = session.scalars(
            select(AllowedLinkDomain.domain).order_by(AllowedLinkDomain.domain)
        ).all()
        languages = _languages(session, message.page_id)
        page_name = session.get(Page, message.page_id).name
    return page(request, "message_edit.html", staff, status, message=message, data=data,
                errors=list(errors), languages=languages, keys=keys, domains=domains,
                blank=BLANK_ROWS, page_name=page_name)  # fmt: skip


@router.get("/messages", response_class=HTMLResponse)
def messages_page(request: Request, staff: Rep):
    author = aliased(User)
    with transaction() as session:
        sends = dict(
            session.execute(
                select(OutboundMessage.message_id, func.count())
                .where(OutboundMessage.status == "sent")
                .group_by(OutboundMessage.message_id)
            ).all()
        )
        reviews = {
            row.message_id: row
            for row in session.execute(
                select(
                    OutboundMessage.message_id,
                    func.count().label("reviewed"),
                    func.count().filter(ReviewItem.verdict == "correct").label("correct"),
                )
                .join(ReviewItem, ReviewItem.outbound_id == OutboundMessage.id)
                .where(ReviewItem.status == "done")
                .group_by(OutboundMessage.message_id)
            )
        }
        query = (
            select(Message, MessageVersion.version, MessageVersion.created_at, author.name)
            .outerjoin(MessageVersion, MessageVersion.id == Message.current_version_id)
            .outerjoin(author, author.id == MessageVersion.created_by)
            .order_by(Message.page_id, Message.status == "archived", Message.key)
        )
        if (pages := scope_ids(session, request)) is not None:
            query = query.where(Message.page_id.in_(pages))
        rows = session.execute(query).all()
        working = working_page(session, request)
        names = page_names(session)
        working_name = session.get(Page, working).name if working else None
    return page(request, "messages.html", staff, rows=rows, sends=sends, reviews=reviews,
                working=working, working_name=working_name, names=names)  # fmt: skip


@router.get("/messages/export.csv")
def export_csv(request: Request, staff: Rep, page_id: str = ""):
    """One Page's messages as a spreadsheet file. UTF-8 with a BOM, so Excel shows Sinhala
    right."""
    with transaction() as session:
        working = working_page(session, request, page_id)
        if working is None:
            raise HTTPException(400, "Choose a Page first.")
        text = messages_csv.export_csv(session, working)
        audit(session, staff.id, "messages_export", "page", working)
    return Response(
        text.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="messages-{working}-{date.today()}.csv"'
            ),
            "Cache-Control": "no-store",
        },
    )


@router.get("/messages/import", response_class=HTMLResponse)
def import_page(request: Request, staff: Admin):
    with transaction() as session:
        pages, working = _page_options(session, request)
    return page(request, "message_import.html", staff, errors=[], changes=None, pages=pages,
                page_id=working)  # fmt: skip


def _page_options(session, request) -> tuple[list[tuple[str, str]], str | None]:
    return [(p.id, p.name) for p in active_pages(session)], working_page(session, request)


@router.post("/messages/import")
async def import_check(request: Request, staff: Admin):
    """Read the file and show what it would change. Nothing is saved."""
    form = await request.form()
    file = form.get("file")
    raw = await file.read(messages_csv.MAX_BYTES + 1) if hasattr(file, "read") else b""
    page_id = str(form.get("page_id", ""))
    return await run_in_threadpool(_import, request, staff, page_id, raw, False)


@router.post("/messages/import/apply")
async def import_apply(request: Request, staff: Admin):
    """Save the file the check page showed (it carries the file's text and Page with it)."""
    form = await request.form()
    text, page_id = str(form.get("csv", "")), str(form.get("page_id", ""))
    return await run_in_threadpool(_import, request, staff, page_id, text, True)


class _CheckOnly(Exception):
    """Raised to roll back a check, so nothing it did stays."""


def _import(request, staff, page_id: str, source: bytes | str, apply: bool):
    """The uploaded file's bytes (a check) or the text the check page carried (the save),
    into one Page."""
    errors, changes, counts, text = [], None, {}, ""
    try:
        text = source if isinstance(source, str) else messages_csv.decode(source)
        with transaction() as session:
            _connected(session, page_id)
            changes = messages_csv.import_csv(session, page_id, text, staff.id)
            counts = {o: sum(c.outcome == o for c in changes) for o in ("new", "changed")}
            if not apply:
                raise _CheckOnly
            if any(counts.values()):
                audit(session, staff.id, "messages_import", "page", page_id, counts)
    except _CheckOnly:
        pass
    except versions.InvalidMessage as exc:
        errors = exc.errors
    with transaction() as session:
        pages = [(p.id, p.name) for p in active_pages(session)]
    return page(
        request, "message_import.html", staff, 400 if errors else 200, errors=errors,
        changes=changes, counts=counts, text=text, applied=apply and not errors,
        pages=pages, page_id=page_id,
    )  # fmt: skip


@router.get("/messages/new", response_class=HTMLResponse)
def new_message_page(request: Request, staff: Admin):
    with transaction() as session:
        pages, working = _page_options(session, request)
    return page(request, "message_new.html", staff, errors=[], key="", name="", pages=pages,
                page_id=working)  # fmt: skip


@router.post("/messages")
async def create_message(request: Request, staff: Admin):
    # The form is read here; the database work runs in a thread, off the event loop.
    return await run_in_threadpool(_create, request, staff, await request.form())


def _create(request, staff, form):
    key, name = str(form.get("key", "")).strip(), str(form.get("name", "")).strip()
    page_id = str(form.get("page_id", ""))
    try:
        with transaction() as session:
            _connected(session, page_id)
            message_id = versions.create_message(session, page_id, key, name, staff.id).id
    except versions.InvalidMessage as exc:
        with transaction() as session:
            pages = [(p.id, p.name) for p in active_pages(session)]
        return page(request, "message_new.html", staff, 400, errors=exc.errors, key=key,
                    name=name, pages=pages, page_id=page_id)  # fmt: skip
    return RedirectResponse(f"/messages/{message_id}/edit", status_code=303)


@router.post("/messages/{message_id}/copy")
def copy_message(request: Request, message_id: int, staff: Admin,
                 page_id: Annotated[str, Form()] = ""):  # fmt: skip
    """A disabled copy on another Page (§26.7)."""
    try:
        with transaction() as session:
            _connected(session, page_id)
            copy_id = versions.copy_message(session, message_id, page_id, staff.id).id
    except versions.InvalidMessage as exc:
        return _message_view(request, message_id, staff, exc.errors, 400)
    return RedirectResponse(f"/messages/{copy_id}", status_code=303)


@router.get("/messages/{message_id}", response_class=HTMLResponse)
def message_page(request: Request, message_id: int, staff: Rep):
    return _message_view(request, message_id, staff)


def _message_view(request, message_id, staff, errors=(), status=200):
    author = aliased(User)
    with transaction() as session:
        message = _message(session, message_id)
        current = session.get(MessageVersion, message.current_version_id or 0)
        history = session.execute(
            select(MessageVersion.version, MessageVersion.created_at, author.name)
            .join(author, author.id == MessageVersion.created_by)
            .where(MessageVersion.message_id == message.id)
            .order_by(MessageVersion.version.desc())
        ).all()
        languages = _languages(session, message.page_id)
        pages = [(p.id, p.name) for p in active_pages(session)]
    others = [(pid, name) for pid, name in pages if pid != message.page_id]
    page_name = dict(pages).get(message.page_id)
    return page(request, "message.html", staff, status, message=message, current=current,
                history=history, errors=list(errors), languages=languages, others=others,
                page_name=page_name)  # fmt: skip


@router.get("/messages/{message_id}/edit", response_class=HTMLResponse)
def edit_page(request: Request, message_id: int, staff: Admin):
    with transaction() as session:
        message = _message(session, message_id)
        current = session.get(MessageVersion, message.current_version_id or 0)
        data = versions.as_data(message, current) if current else {
            "name": message.name, "model_available": False, "description": "",
            "link_message": False, "variants": {}, "buttons": [], "triggers": [],
        }  # fmt: skip
    return _editor(request, staff, message, data)


@router.post("/messages/{message_id}")
async def save_message(request: Request, message_id: int, staff: Admin):
    return await run_in_threadpool(_save, request, message_id, staff, await request.form())


def _save(request, message_id, staff, form):
    with transaction() as session:
        data = form_data(form, _languages(session, _message(session, message_id).page_id))
    try:
        with transaction() as session:
            versions.save_version(session, message_id, data, staff.id)
    except versions.InvalidMessage as exc:
        with transaction() as session:
            message = _message(session, message_id)
        return _editor(request, staff, message, data, exc.errors, 400)
    return RedirectResponse(f"/messages/{message_id}", status_code=303)


@router.post("/messages/{message_id}/validate", response_class=HTMLResponse)
async def validate_message(request: Request, message_id: int, staff: Admin):
    """Live checks while editing (HTMX). Nothing is saved."""
    return await run_in_threadpool(_validate, request, message_id, staff, await request.form())


def _validate(request, message_id, staff, form):
    with transaction() as session:
        message = _message(session, message_id)
        catalog = versions.load_catalog(session, message.page_id)
        errors = validate_version(form_data(form, catalog.languages), message.key, catalog)
    return page(request, "message_errors.html", staff, errors=errors, checked=True)


def _status_change(request, message_id, staff, change):
    try:
        with transaction() as session:
            change(session, message_id, staff.id)
    except versions.InvalidMessage as exc:
        return _message_view(request, message_id, staff, exc.errors, 400)
    return RedirectResponse(f"/messages/{message_id}", status_code=303)


@router.post("/messages/{message_id}/enable")
def enable(request: Request, message_id: int, staff: Admin):
    return _status_change(request, message_id, staff, versions.enable)


@router.post("/messages/{message_id}/disable")
def disable(request: Request, message_id: int, staff: Admin):
    """Also cancels unsent replies that use it and hands those chats to staff."""
    return _status_change(request, message_id, staff, versions.disable)


@router.post("/messages/{message_id}/archive")
def archive(request: Request, message_id: int, staff: Admin):
    return _status_change(request, message_id, staff, versions.archive)


@router.get("/messages/{message_id}/preview", response_class=HTMLResponse)
def preview(request: Request, message_id: int, staff: Rep, version: int | None = None):
    """Each variant as the customer sees it, with a sample name and with no name."""
    with transaction() as session:
        message = _message(session, message_id)
        query = select(MessageVersion).where(MessageVersion.message_id == message.id)
        if version is None:
            query = query.where(MessageVersion.id == (message.current_version_id or 0))
        else:
            query = query.where(MessageVersion.version == version)
        shown = session.scalars(query).one_or_none()
        if shown is None:
            raise HTTPException(404, "No such version.")
        previews = []
        for lang in _languages(session, message.page_id):
            try:
                previews.append((lang, render(shown, lang, SAMPLE_NAME), render(shown, lang, None)))
            except NoVariant:
                continue
    return page(request, "message_preview.html", staff, message=message, shown=shown,
                previews=previews, sample=SAMPLE_NAME)  # fmt: skip


@router.get("/messages/{message_id}/versions/{number}", response_class=HTMLResponse)
def version_page(request: Request, message_id: int, number: int, staff: Rep):
    """One version, with what changed from the one before."""
    with transaction() as session:
        message = _message(session, message_id)
        both = {
            v.version: v
            for v in session.scalars(
                select(MessageVersion).where(
                    MessageVersion.message_id == message.id,
                    MessageVersion.version.in_((number - 1, number)),
                )
            )
        }
        if number not in both:
            raise HTTPException(404, "No such version.")
        before = _dump(version_data(both[number - 1])) if number - 1 in both else []
        after = _dump(version_data(both[number]))
        diff = list(
            difflib.unified_diff(before, after, f"v{number - 1}", f"v{number}", lineterm="")
        )
    return page(request, "message_version.html", staff, message=message, number=number,
                diff=diff, after=after)  # fmt: skip


def _dump(data: dict) -> list[str]:
    return json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True).splitlines()
