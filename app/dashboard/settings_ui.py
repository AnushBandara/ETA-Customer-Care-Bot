"""Settings for admins (plan S14.6, design §6.7): sensitive terms, link domains, review mode,
thresholds, labels, the Messenger profile, the start message, and active hours. Every change
is audited and applies on the next decision, without a restart."""

import re
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from app.config import get_settings
from app.dashboard.auth import Admin, Staff
from app.dashboard.common import audit, back, page, set_setting
from app.db.models.handoffs import ContactLabel, LabelDefinition
from app.db.models.messages import AllowedLinkDomain, Message, MessageVersion, SensitiveTerm
from app.db.session import transaction
from app.db.settings import get_setting
from app.messages.validate import LANGUAGES
from app.routing.normalize import normalize
from app.routing.sensitive import HUMAN
from app.tools import labels as label_tool
from app.tools import messenger_profile
from app.tools.messages import DOMAIN_RE

MAX_TERM = 100
MAX_ICE_BREAKERS = messenger_profile.MAX_ICE_BREAKERS
HOUR_RE = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
# name: (minimum, maximum, default), design §6.7
NUMBERS = {
    "reply_deadline_seconds": (30, 86400, 300),
    "debounce_ms": (0, 10000, 1500),
    "near_cap_warning_percent": (1, 100, 80),
    "model_context_turns": (0, 10, 4),
    "model_max_input_tokens": (200, 8000, 3000),
    "model_max_output_tokens": (20, 500, 60),
}
# Alert timing: name: (minimum, maximum, default, label for the form), design §17.3
ALERT_NUMBERS = {
    "webhook_silent_minutes": (5, 1440, 30, "Alert when Facebook sends no message for (minutes)"),
    "alert_repeat_minutes": (5, 1440, 30, "While a problem lasts, remind again every (minutes)"),
}
SUITABILITY = ("high", "medium", "low")

router = APIRouter()


class SettingsError(ValueError):
    pass


def topics(session) -> list[str]:
    return sorted({HUMAN, *session.scalars(select(SensitiveTerm.topic).distinct())})


def settings_view(session) -> dict:
    label_counts = {}
    for key, status, count in session.execute(
        select(ContactLabel.label_key, ContactLabel.sync_status, func.count()).group_by(
            ContactLabel.label_key, ContactLabel.sync_status
        )
    ):
        label_counts.setdefault(key, {})[status] = count
    return {
        "terms": session.scalars(
            select(SensitiveTerm).order_by(SensitiveTerm.topic, SensitiveTerm.normalized_term)
        ).all(),
        "topics": topics(session),
        "languages": LANGUAGES,
        "domains": session.scalars(
            select(AllowedLinkDomain.domain).order_by(AllowedLinkDomain.domain)
        ).all(),
        "review_mode": get_setting(session, "review_mode", "all"),
        "review_percent": get_setting(session, "review_sample_percent", 20),
        "numbers": {k: get_setting(session, k, v[2]) for k, v in NUMBERS.items()},
        "limits": NUMBERS,
        "alert_numbers": {k: get_setting(session, k, v[2]) for k, v in ALERT_NUMBERS.items()},
        "alert_limits": ALERT_NUMBERS,
        "suitability": get_setting(session, "model_suitability_min", "high"),
        "suitabilities": SUITABILITY,
        "labels": session.scalars(select(LabelDefinition).order_by(LabelDefinition.key)).all(),
        "label_counts": label_counts,
        "menu": {
            **messenger_profile.DEFAULT_MENU_LABELS,
            **(get_setting(session, "menu_labels") or {}),
        },
        "ice_breakers": list(get_setting(session, "ice_breakers") or []),
        "max_ice_breakers": MAX_ICE_BREAKERS,
        "start_key": get_setting(session, "start_message_key"),
        "enabled_keys": session.scalars(
            select(Message.key).where(Message.status == "enabled").order_by(Message.key)
        ).all(),
        "hours": get_setting(session, "active_hours") or {"start": "08:00", "end": "23:00"},
    }


def _settings_page(request: Request, staff: Staff, notice=None, error=None, status=200):
    with transaction() as session:
        view = settings_view(session)
    return page(request, "settings.html", staff, status, notice=notice, error=error, **view)


def _apply(request, staff, action, next_url="/settings"):
    try:
        with transaction() as session:
            action(session)
    except (SettingsError, messenger_profile.ProfileError) as exc:
        return _settings_page(request, staff, error=str(exc), status=400)
    return back(next_url, "/settings")


def _int(value: str, name: str, low: int, high: int) -> int:
    if not value.strip().isdecimal() or not low <= int(value) <= high:
        raise SettingsError(f"{name}: a whole number from {low} to {high}.")
    return int(value)


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, staff: Admin):
    return _settings_page(request, staff)


@router.post("/settings/terms")
def add_term(
    request: Request,
    staff: Admin,
    term: Annotated[str, Form()] = "",
    topic: Annotated[str, Form()] = "",
    language: Annotated[str, Form()] = "",
):
    def action(session):
        normalized = normalize(term)
        if not normalized or len(normalized) > MAX_TERM:
            raise SettingsError(f"Enter a term of 1-{MAX_TERM} characters.")
        if topic not in topics(session):
            raise SettingsError("Choose a topic.")
        if language and language not in LANGUAGES:
            raise SettingsError("Choose a language.")
        session.execute(
            insert(SensitiveTerm)
            .values(normalized_term=normalized, topic=topic, language=language or None)
            .on_conflict_do_nothing()
        )
        audit(session, staff.id, "term_add", "sensitive_term", normalized, {"topic": topic})

    return _apply(request, staff, action)


@router.post("/settings/terms/{term_id}/delete")
def delete_term(request: Request, term_id: int, staff: Admin):
    def action(session):
        term = session.get(SensitiveTerm, term_id)
        if term is not None:
            audit(session, staff.id, "term_delete", "sensitive_term", term.normalized_term,
                  {"topic": term.topic})  # fmt: skip
            session.delete(term)

    return _apply(request, staff, action)


@router.post("/settings/domains")
def add_domain(request: Request, staff: Admin, domain: Annotated[str, Form()] = ""):
    def action(session):
        value = domain.strip().lower()
        if not DOMAIN_RE.fullmatch(value):
            raise SettingsError("Enter a domain such as example.com.")
        session.execute(insert(AllowedLinkDomain).values(domain=value).on_conflict_do_nothing())
        audit(session, staff.id, "domain_add", "link_domain", value)

    return _apply(request, staff, action)


@router.post("/settings/domains/delete")
def delete_domain(request: Request, staff: Admin, domain: Annotated[str, Form()] = ""):
    """Refused while a current message has a link that only this domain allows."""

    def covered(host: str, domains) -> bool:
        return any(host == d or host.endswith(f".{d}") for d in domains)

    def action(session):
        value = domain.strip().lower()
        remaining = set(session.scalars(select(AllowedLinkDomain.domain))) - {value}
        links = session.scalars(
            select(func.unnest(MessageVersion.links))
            .join(Message, Message.current_version_id == MessageVersion.id)
            .where(Message.status != "archived")
        ).all()
        # A link may be written without a scheme (www.example.com), as the client writes them.
        hosts = {urlsplit(link if "://" in link else f"https://{link}").hostname for link in links}
        for host in {(h or "").lower() for h in hosts}:
            if covered(host, {value}) and not covered(host, remaining):
                raise SettingsError(f"A message still links to {host}. Change it first.")
        removed = session.execute(
            delete(AllowedLinkDomain).where(AllowedLinkDomain.domain == value)
        ).rowcount
        if removed:
            audit(session, staff.id, "domain_delete", "link_domain", value)

    return _apply(request, staff, action)


@router.post("/settings/review")
def review_mode(
    request: Request,
    staff: Admin,
    mode: Annotated[str, Form()] = "",
    percent: Annotated[str, Form()] = "",
    next: Annotated[str, Form()] = "",
):
    def action(session):
        if mode not in ("all", "sample"):
            raise SettingsError("Choose every reply or a sample.")
        set_setting(session, "review_mode", mode, staff.id)
        if mode == "sample":
            share = _int(percent, "Sample percent", 1, 100)
            set_setting(session, "review_sample_percent", share, staff.id)

    return _apply(request, staff, action, next or "/settings")


@router.post("/settings/thresholds")
async def thresholds(request: Request, staff: Admin):
    form = await request.form()

    def action(session):
        suitability = str(form.get("model_suitability_min", ""))
        if suitability not in SUITABILITY:
            raise SettingsError("Choose the lowest suitability the model may send with.")
        values = {
            name: _int(str(form.get(name, "")), name, low, high)
            for name, (low, high, _) in NUMBERS.items()
        }
        set_setting(session, "model_suitability_min", suitability, staff.id)
        for name, value in values.items():
            set_setting(session, name, value, staff.id)

    return await run_in_threadpool(_apply, request, staff, action)


@router.post("/settings/alerts")
async def alert_timing(request: Request, staff: Admin):
    form = await request.form()

    def action(session):
        values = {
            name: _int(str(form.get(name, "")), label, low, high)
            for name, (low, high, _, label) in ALERT_NUMBERS.items()
        }
        for name, value in values.items():
            set_setting(session, name, value, staff.id)

    return await run_in_threadpool(_apply, request, staff, action)


@router.post("/settings/start")
def start_message(request: Request, staff: Admin, key: Annotated[str, Form()] = ""):
    def action(session):
        enabled = session.scalars(select(Message.key).where(Message.status == "enabled")).all()
        if key and key not in enabled:
            raise SettingsError("Choose an enabled message.")
        set_setting(session, "start_message_key", key or None, staff.id)

    return _apply(request, staff, action)


@router.post("/settings/hours")
def active_hours(
    request: Request,
    staff: Admin,
    start: Annotated[str, Form()] = "",
    end: Annotated[str, Form()] = "",
):
    def action(session):
        if not (HOUR_RE.fullmatch(start) and HOUR_RE.fullmatch(end)):
            raise SettingsError("Enter times as HH:MM.")
        hours = {"start": start, "end": end, "tz": get_settings().tz_display}
        set_setting(session, "active_hours", hours, staff.id)

    return _apply(request, staff, action)


@router.post("/settings/profile")
async def profile(request: Request, staff: Admin):
    """The persistent menu labels and ice breakers. Push to Meta is a separate step."""
    form = await request.form()
    menu = {
        key: str(form.get(f"menu.{key}", "")).strip()
        for key in messenger_profile.DEFAULT_MENU_LABELS
    }
    breakers = [
        {"question": str(form.get(f"ib{i}.question", "")).strip(),
         "payload": str(form.get(f"ib{i}.payload", "")).strip()}
        for i in range(MAX_ICE_BREAKERS)
    ]  # fmt: skip
    breakers = [b for b in breakers if b["question"] or b["payload"]]

    def action(session):
        messenger_profile.build(menu, breakers)  # raises ProfileError with the problem
        set_setting(session, "menu_labels", menu, staff.id)
        set_setting(session, "ice_breakers", breakers, staff.id)

    return await run_in_threadpool(_apply, request, staff, action)


@router.post("/settings/profile/push")
def push_profile(request: Request, staff: Admin):
    try:
        body = messenger_profile.push()
    except messenger_profile.ProfileError as exc:
        return _settings_page(request, staff, error=f"Push failed: {exc}", status=400)
    with transaction() as session:
        audit(session, staff.id, "profile_push", "messenger_profile", "page")
    count = sum(len(group["call_to_actions"]) for group in body.get("ice_breakers", []))
    return _settings_page(request, staff, notice=f"Pushed the menu and {count} ice breakers.")


@router.post("/settings/labels/sync")
def sync_labels(request: Request, staff: Admin):
    try:
        counts = label_tool.sync()
    except label_tool.SyncError as exc:
        return _settings_page(request, staff, error=f"Label sync failed: {exc}", status=400)
    with transaction() as session:
        audit(session, staff.id, "labels_sync", "labels", "page", counts)
    summary = ", ".join(f"{k} {v}" for k, v in counts.items())
    return _settings_page(request, staff, notice=f"Labels synced: {summary}.")
