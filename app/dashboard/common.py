"""Helpers shared by the dashboard pages (plan S14)."""

from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.dashboard.auth import Staff
from app.dashboard.templating import templates
from app.db.models.pages import Page
from app.db.models.system import AuditLog, Setting
from app.db.session import transaction
from app.pages import active_pages

MAX_USD = Decimal(100_000)  # far above any cap this bot needs
PAGE_COOKIE = "eta_page"  # the Page the lists show; none or unknown means every Page (§26.7)


def chosen_page_id(request: Request) -> str | None:
    return request.cookies.get(PAGE_COOKIE) or None


def page_scope(session: Session, request: Request) -> list[Page]:
    """The Pages the lists show: the chosen one, or every connected Page."""
    pages = active_pages(session)
    chosen = chosen_page_id(request)
    return [p for p in pages if p.id == chosen] or pages


def scope_ids(session: Session, request: Request) -> list[str] | None:
    """IDs to filter lists by, or None for every Page (removed ones included)."""
    chosen = chosen_page_id(request)
    pages = [p.id for p in active_pages(session)]
    return [chosen] if chosen in pages else None


def page_names(session: Session) -> dict[str, str]:
    """Page names by ID, to show in lists, or {} with one Page, where they add nothing."""
    names = dict(session.execute(select(Page.id, Page.name)).all())
    return names if len(active_pages(session)) > 1 else {}


def page_choice(request: Request) -> dict:
    """For the header's Page switcher (base.html)."""
    with transaction() as session:
        pages = [(p.id, p.name) for p in active_pages(session)]
    chosen = chosen_page_id(request)
    return {"pages": pages, "chosen": chosen if chosen in dict(pages) else ""}


templates.env.globals["page_choice"] = page_choice


def page(request: Request, template: str, staff: Staff, status: int = 200, **context) -> Response:
    return templates.TemplateResponse(
        request, template, {"staff": staff, **context}, status_code=status
    )


def audit(session: Session, actor_id: int | None, action: str, target_type: str,
          target_id: Any, details: dict | None = None) -> None:  # fmt: skip
    session.add(
        AuditLog(
            actor_id=actor_id, action=action, target_type=target_type,
            target_id=str(target_id), details=details or {},
        )
    )  # fmt: skip


def set_setting(session: Session, key: str, value: Any, user_id: int) -> None:
    """Store a runtime setting and audit the change. Handlers read it on their next run."""
    session.execute(
        insert(Setting)
        .values(key=key, value=value, updated_by=user_id)
        .on_conflict_do_update(
            index_elements=["key"],
            set_={"value": value, "updated_by": user_id, "updated_at": func.now()},
        )
    )
    audit(session, user_id, "setting_change", "setting", key, {"value": value})


def now(session: Session):
    return session.scalar(select(func.now()))


def safe_next(target: str | None, default: str) -> str:
    """Only a path on this site, so a form cannot send staff elsewhere."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return default


def back(target: str | None, default: str) -> RedirectResponse:
    return RedirectResponse(safe_next(target, default), status_code=303)


def parse_usd(text: str) -> int:
    """'12.50' or '$12.50' to micro-USD. Raises ValueError for anything else."""
    try:
        amount = Decimal(text.strip().removeprefix("$").replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError("Enter an amount in US dollars, such as 12.50.") from exc
    if not amount.is_finite() or amount < 0 or amount > MAX_USD:
        raise ValueError("Enter an amount in US dollars, such as 12.50.")
    micro = amount * 1_000_000
    if micro != micro.to_integral_value():
        raise ValueError("Use at most six decimal places.")
    return int(micro)
