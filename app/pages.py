"""Connecting, changing, and removing Pages, and the language list (design §26, PAGE-01 to
PAGE-04, LANG-04).

A Page is paused with a MANUAL_PAUSE blocker for it, like every other pause (§15.6). A new
Page starts with a cap of 0, so its NO_CAP blocker keeps it quiet until an admin sets one.
"""

import logging
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass

import httpx
from sqlalchemy import any_, func, literal, select, text, update
from sqlalchemy.orm import Session

from app.budget.blockers import open_blocker, resolve_blocker
from app.budget.periods import current_period
from app.config import get_settings
from app.db.models.budget import AutomationBlocker, ModelPrice
from app.db.models.messages import Message
from app.db.models.pages import BUILTIN_LANGUAGES, Language, Page, TelegramConnection
from app.db.models.system import AuditLog
from app.db.session import transaction
from app.meta import errors
from app.meta import graph as meta_graph
from app.meta.tokens import encrypt
from app.routing.language import SCRIPTS
from app.routing.model_client import BUILTIN, Languages
from app.tools.messenger_profile import MAX_MENU_TITLE

log = logging.getLogger(__name__)

RELOAD_SECONDS = 30.0  # how long the webhook trusts its list of connected Pages (§26.3)
UNKNOWN_RELOAD_SECONDS = 5.0  # an event for an unknown Page reloads it, at most this often
MAX_NAME = 100
MAX_MENU_LABEL = MAX_MENU_TITLE  # Meta persistent menu title limit
CODE_RE = re.compile(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})?")  # BCP 47 style: ta, hi, si-Latn
_connected: tuple[float, frozenset[str]] = (0.0, frozenset())


class PageError(ValueError):
    """A Page or language change that cannot be made. The message is for the admin."""


def connected_ids(wanted: Iterable[str] = ()) -> frozenset[str]:
    """IDs of the Pages whose events are accepted: every Page not removed. Reloaded every
    RELOAD_SECONDS, and sooner when an event names a Page not in the list (`wanted`), so a
    Page just added in the dashboard is heard at once. Unknown Pages reload it at most every
    UNKNOWN_RELOAD_SECONDS, so a stream of foreign events cannot load the database."""
    global _connected
    loaded_at, ids = _connected
    age = time.monotonic() - loaded_at
    unknown = any(page_id not in ids for page_id in wanted)
    if loaded_at and age < RELOAD_SECONDS and not (unknown and age >= UNKNOWN_RELOAD_SECONDS):
        return ids
    with transaction() as session:
        ids = frozenset(session.scalars(select(Page.id).where(Page.status == "active")))
    _connected = (time.monotonic(), ids)
    return ids


def forget_connected() -> None:
    """Reload the Page list on the next event (after a change in this process)."""
    global _connected
    _connected = (0.0, frozenset())


def active_pages(session: Session) -> list[Page]:
    return list(session.scalars(select(Page).where(Page.status == "active").order_by(Page.name)))


def language_codes(session: Session) -> list[str]:
    """Every language in the shared list, built-in first (LANG-04)."""
    return list(
        session.scalars(select(Language.code).order_by(Language.builtin.desc(), Language.code))
    )


def oldest_page(session: Session) -> str | None:
    """The first connected Page, for tools run without --page."""
    return session.scalar(
        select(Page.id).where(Page.status == "active").order_by(Page.created_at, Page.id).limit(1)
    )


def page_languages(session: Session, page: Page) -> list[Language]:
    """The Page's languages, in the Page's order."""
    rows = {lang.code: lang for lang in session.scalars(select(Language))}
    return [rows[code] for code in page.languages if code in rows]


def prompt_languages(session: Session, page: Page) -> Languages:
    """The Page's languages as the model sees them (§26.4). The built-in three keep the
    wording S21 evaluated."""
    builtin = {entry[0]: entry for entry in BUILTIN}
    return tuple(
        builtin.get(lang.code, (lang.code, lang.name, lang.name))
        for lang in page_languages(session, page)
    )


def detection_scripts(session: Session, page: Page) -> dict[str, str]:
    """Added languages of the Page that have an alphabet: code -> script (§26.5)."""
    if set(page.languages) <= set(BUILTIN_LANGUAGES):
        return {}  # the usual case, without a query
    return {
        lang.code: lang.script
        for lang in page_languages(session, page)
        if not lang.builtin and lang.script
    }


@dataclass(frozen=True)
class Checked:
    page_id: str
    name: str


def check_token(token: str) -> Checked:
    """Ask Meta which Page a token belongs to. Raises PageError with a plain reason."""
    token = (token or "").strip()
    if not token:
        raise PageError("Paste the Page access token.")
    try:
        response = meta_graph.client_for(token).whoami()
    except httpx.HTTPError as exc:
        response = exc
    outcome = errors.classify(response)
    if outcome.kind != errors.OK:
        raise PageError(f"Meta did not accept this token ({outcome.reason}).")
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not body.get("id"):
        raise PageError("Meta did not say which Page this token belongs to.")
    return Checked(str(body["id"]), str(body.get("name") or body["id"]))


def subscribe(token: str, page_id: str) -> None:
    """Subscribe the app to the Page's webhook fields (§26.3). Raises PageError."""
    try:
        response = meta_graph.client_for(token, page_id).subscribe()
    except httpx.HTTPError as exc:
        response = exc
    outcome = errors.classify(response)
    if outcome.kind != errors.OK:
        raise PageError(f"Meta did not subscribe the app to this Page ({outcome.reason}).")


def add_page(token: str, user_id: int, name: str | None = None) -> str:
    """Connect a Page from its token (PAGE-01): check it, subscribe the app, then save the
    Page with the token encrypted, a cap of 0 (NO_CAP), and the built-in languages. A removed
    Page comes back with the new token. Network calls happen before the transaction.
    Returns the Page ID. Labels and the Messenger profile follow with setup_page."""
    token = (token or "").strip()
    checked = check_token(token)
    with transaction() as session:  # one way in per Page, or every customer is answered twice
        browser = session.get(Page, f"fbweb:{checked.page_id}")
        if browser is not None and browser.status != "removed":
            raise PageError(
                f"{browser.name} is answered through the browser. Remove it first (Pages), "
                "then connect the Page with its token."
            )
    subscribe(token, checked.page_id)
    with transaction() as session:
        page = session.get(Page, checked.page_id)
        if page is not None and page.status != "removed":
            raise PageError(f"{page.name} is already connected.")
        if page is None:
            page = Page(id=checked.page_id, name="", created_by=user_id)
            session.add(page)
        page.name = _name(name or checked.name)
        page.status = "active"
        page.token_encrypted = encrypt(token)
        page.token_checked_at = func.now()
        session.flush()
        period = current_period(session, page.id, lock=True)
        if period.cap_micro <= 0:
            details = "New Page. Set a monthly cap above 0."
            open_blocker(session, "NO_CAP", details, user_id, page.id)
        _audit(session, user_id, "page_add", page.id, {"name": page.name})
    forget_connected()
    return checked.page_id


def setup_page(page_id: str) -> list[str]:
    """Map the Page's labels and push its Messenger profile. Returns problems as plain
    sentences; the Page stays connected either way and an admin can retry."""
    from app.tools import labels, messenger_profile  # the tools import this module's users

    problems = []
    try:
        labels.sync(page_id)
    except (labels.SyncError, KeyError) as exc:
        problems.append(f"Labels were not set up: {exc}")
    try:
        messenger_profile.push(page_id)
    except messenger_profile.ProfileError as exc:
        problems.append(f"The Messenger menu was not set up: {exc}")
    return problems


def replace_token(page_id: str, token: str, user_id: int) -> None:
    """Save a new token for a connected Page, after Meta confirms it is this Page's. The
    call to Meta happens before the transaction, as in add_page."""
    checked = check_token(token)
    if checked.page_id != page_id:
        raise PageError("This token belongs to another Page.")
    with transaction() as session:
        page = _page(session, page_id)
        page.token_encrypted = encrypt(token.strip())
        page.token_checked_at = func.now()
        _audit(session, user_id, "page_token", page.id, {})


def update_page(session: Session, page_id: str, user_id: int, *, name: str,
                languages: list[str], model_languages: list[str], human_label: str,
                start_message_key: str | None,
                translate_languages: list[str] | None = None,
                language_detector: str | None = None,
                default_language: str | None = None) -> None:  # fmt: skip
    """Change a Page's name, languages, model and translation languages, language detector,
    default language (None: no default), menu label, and start message. Without
    `translate_languages` the current ones stay (those still under the model); without
    `language_detector` the current one stays."""
    page = _page(session, page_id)
    known = {lang.code: lang for lang in session.scalars(select(Language))}
    languages = list(dict.fromkeys(languages))
    problems = []
    if not languages:
        problems.append("Choose at least one language.")
    unknown = [code for code in languages if code not in known]
    if unknown:
        problems.append(f"Unknown languages: {', '.join(unknown)}.")
    scripts = [known[c].script for c in languages if c in known and known[c].script]
    if len(scripts) != len(set(scripts)):
        problems.append("Two languages with the same alphabet cannot share a Page.")
    if not set(model_languages) <= set(languages):
        problems.append("The AI can only be on for the Page's own languages.")
    wanted = page.translate_languages if translate_languages is None else translate_languages
    wanted = [c for c in dict.fromkeys(wanted) if c in set(model_languages)]
    newly = set(wanted) - set(page.translate_languages or ())
    untested = sorted(newly - set(translation_tested(session, page.id)))
    if untested:  # RPL-05: only after an evaluation run with translation
        problems.append(
            f"Translation for {', '.join(untested)} needs an evaluation run with translation "
            f"first (at least {MIN_TRANSLATED_CASES} scored cases in that language)."
        )
    detector = language_detector or page.language_detector
    if detector not in DETECTORS:
        problems.append(f"Language detection must be one of {', '.join(DETECTORS)}.")
    elif detector != "words" and detector != page.language_detector:
        settings = get_settings()
        price = session.get(ModelPrice, settings.detect_price_version or "")
        if not settings.detect_model:
            problems.append("AI language detection needs a detection model (DETECT_MODEL).")
        elif price is None or price.model != settings.detect_model:
            problems.append(
                "AI language detection needs a price for the detection model "
                "(DETECT_PRICE_VERSION, on the Spend screen)."
            )
    default = (default_language or "").strip() or None
    if default and default not in languages:
        problems.append("The default language must be one of the Page's languages.")
    label = (human_label or "").strip()
    if not 1 <= len(label) <= MAX_MENU_LABEL:
        problems.append(f"'Talk to a person' label: 1-{MAX_MENU_LABEL} characters.")
    key = (start_message_key or "").strip() or None
    if key and not session.scalar(
        select(Message.id).where(
            Message.page_id == page.id, Message.key == key, Message.status == "enabled"
        )
    ):
        problems.append(f"Start message {key} is not an enabled message of this Page.")
    try:
        name = _name(name)
    except PageError as exc:
        problems.append(str(exc))
    if problems:
        raise PageError(" ".join(problems))
    before = {"languages": page.languages, "model_languages": page.model_languages,
              "translate_languages": page.translate_languages,
              "language_detector": page.language_detector,
              "default_language": page.default_language}  # fmt: skip
    page.name = name
    page.languages = languages
    page.model_languages = [c for c in languages if c in set(model_languages)]
    page.translate_languages = [c for c in page.model_languages if c in set(wanted)]
    page.language_detector = detector
    page.default_language = default
    page.menu_human_label = label
    page.start_message_key = key
    _audit(session, user_id, "page_update", page.id, {"before": before})


def set_ice_breakers(session: Session, page_id: str, breakers: list, user_id: int) -> None:
    from app.tools.messenger_profile import ProfileError, build

    page = _page(session, page_id)
    try:
        build(page.menu_human_label, [], breakers)
    except ProfileError as exc:
        raise PageError(str(exc)) from exc
    page.ice_breakers = breakers
    _audit(session, user_id, "page_ice_breakers", page.id, {"count": len(breakers)})


def pause(session: Session, page_id: str, user_id: int) -> bool:
    _page(session, page_id)
    return open_blocker(session, "MANUAL_PAUSE", "Paused by an admin.", user_id, page_id)


def resume(session: Session, page_id: str, user_id: int) -> bool:
    """Raises budget.blockers.CannotResolve if the Page has no budget left."""
    _page(session, page_id)
    return resolve_blocker(session, "MANUAL_PAUSE", user_id, page_id)


def remove_page(session: Session, page_id: str, user_id: int) -> None:
    """Stop intake and replies for the Page and forget its token (PAGE-04). History stays.
    Call unsubscribe_quietly first, while the token is still there."""
    page = _page(session, page_id)
    page.status = "removed"
    page.token_encrypted = None
    # Its blockers end with it: nothing can clear them later (the Page leaves every screen).
    session.execute(
        update(AutomationBlocker)
        .where(AutomationBlocker.page_id == page.id, AutomationBlocker.resolved_at.is_(None))
        .values(resolved_at=func.now(), resolved_by=user_id)
    )
    # A Telegram account's connection goes back to ignored; approving it again restores the Page.
    session.execute(
        update(TelegramConnection)
        .where(TelegramConnection.page_id == page.id, TelegramConnection.status == "approved")
        .values(status="ignored", updated_at=func.now())
    )
    _audit(session, user_id, "page_remove", page.id, {})
    forget_connected()


def unsubscribe_quietly(page_id: str) -> None:
    try:
        meta_graph.graph(page_id).unsubscribe()
    except Exception:  # best effort: events for a removed Page are ignored anyway
        log.info("unsubscribe for page %s failed", page_id)


def add_language(session: Session, code: str, name: str, menu_label: str, script: str | None,
                 user_id: int) -> Language:  # fmt: skip
    """Add a language to the shared list (LANG-04). A Page uses it once an admin adds it
    there. `script` is the alphabet the system recognizes it by, or None."""
    code = (code or "").strip()
    problems = []
    if not CODE_RE.fullmatch(code):
        problems.append("Code: a short language code such as ta or hi.")
    elif session.scalar(select(Language.code).where(func.lower(Language.code) == code.lower())):
        problems.append(f"{code} is already in the list.")  # si-latn is si-Latn (CSV columns)
    name, menu_label, script = _language_fields(name, menu_label, script, problems)
    if problems:
        raise PageError(" ".join(problems))
    language = Language(code=code, name=name, menu_label=menu_label, script=script,
                        created_by=user_id)  # fmt: skip
    session.add(language)
    _audit(session, user_id, "language_add", code, {"name": name, "script": script})
    return language


def update_language(session: Session, code: str, name: str, menu_label: str,
                    script: str | None, user_id: int) -> None:  # fmt: skip
    """Change a language's name, menu label, or alphabet. The built-in three keep their
    alphabet, because the built-in detector handles them."""
    language = session.get(Language, code)
    if language is None:
        raise PageError(f"No language {code}.")
    problems: list[str] = []
    name, menu_label, script = _language_fields(name, menu_label, script, problems)
    if language.builtin and script != language.script:
        problems.append("The alphabet of a built-in language cannot change.")
    if script is not None and script != language.script:
        problems += _script_clashes(session, code, script)
    if problems:
        raise PageError(" ".join(problems))
    language.name, language.menu_label, language.script = name, menu_label, script
    _audit(session, user_id, "language_update", code, {})


def _script_clashes(session: Session, code: str, script: str) -> list[str]:
    """Pages where this language would share its alphabet with another of their languages."""
    others = set(
        session.scalars(
            select(Language.code).where(Language.script == script, Language.code != code)
        )
    )
    names = [
        page.name
        for page in session.scalars(select(Page).where(literal(code) == any_(Page.languages)))
        if others & set(page.languages)
    ]
    if not names:
        return []
    return [f"Another language on {', '.join(names)} already uses this alphabet."]


def _language_fields(name, menu_label, script, problems: list[str]):
    name, menu_label = (name or "").strip(), (menu_label or "").strip()
    script = (script or "").strip() or None
    if not 1 <= len(name) <= MAX_NAME:
        problems.append(f"Name: 1-{MAX_NAME} characters.")
    if not 1 <= len(menu_label) <= MAX_MENU_LABEL:
        problems.append(f"Menu label: 1-{MAX_MENU_LABEL} characters.")
    if script is not None and script not in SCRIPTS:
        problems.append("Alphabet: choose one from the list, or none.")
    return name, menu_label, script


def _page(session: Session, page_id: str) -> Page:
    page = session.get(Page, page_id)
    if page is None or page.status == "removed":
        raise PageError("No such connected Page.")
    return page


def _name(name: str) -> str:
    name = (name or "").strip()
    if not 1 <= len(name) <= MAX_NAME:
        raise PageError(f"Page name: 1-{MAX_NAME} characters.")
    return name


def _audit(session: Session, user_id: int, action: str, target: str, details: dict) -> None:
    target_type = "language" if action.startswith("language") else "page"
    session.add(AuditLog(actor_id=user_id, action=action, target_type=target_type,
                         target_id=target, details=details))  # fmt: skip


MIN_TRANSLATED_CASES = 20  # scored cases in a language before translation can be switched on
# How a turn's language is found (§29), as shown on the Page screen.
DETECTORS = {
    "words": "Word lists",
    "ai_unsure": "AI when the word lists are unsure",
    "ai_always": "AI for every message",
}

# Per language: the Page's latest finished rules+model evaluation run, with or without
# translation, that scored enough cases in it, with that run's precision for the language
# (design §28.7). A case whose call failed (eval_error, model_timeout, ...) is not scored.
_TRANSLATION_RUNS = """
WITH per_run AS (
  SELECT r.id, r.finished_at, c.expected_language AS language,
         count(*) FILTER (WHERE (cardinality(c.acceptable_keys) > 0
                                 OR c.handoff_required IS NOT NULL)
                          AND (x.reason IS NULL OR (x.reason NOT LIKE 'eval\\_error%'
                                                   AND x.reason NOT LIKE 'model\\_%'))) AS scored,
         count(*) FILTER (WHERE x.reason IS NULL AND x.choice <> 'HANDOFF'
                          AND (cardinality(c.acceptable_keys) > 0
                               OR c.handoff_required IS NOT NULL)) AS sent,
         count(*) FILTER (WHERE x.reason IS NULL AND c.handoff_required IS NOT TRUE
                          AND x.choice = ANY(c.acceptable_keys)) AS correct
  FROM eval.runs r JOIN eval.results x ON x.run_id = r.id JOIN eval.cases c ON c.id = x.case_id
  WHERE r.translate = :translate AND r.route = 'rules+model' AND r.page = :page
    AND r.finished_at IS NOT NULL
  GROUP BY r.id, r.finished_at, c.expected_language
)
SELECT DISTINCT ON (language) language, id, finished_at, scored, sent, correct
FROM per_run WHERE scored >= :least AND language IS NOT NULL
ORDER BY language, id DESC
"""


def translation_tested(session: Session, page_id: str, translate: bool = True) -> dict[str, dict]:
    """language -> the latest qualifying evaluation run with translation (or, with
    translate=False, without it, for comparison) (§28.7)."""
    rows = session.execute(
        text(_TRANSLATION_RUNS),
        {"page": page_id, "least": MIN_TRANSLATED_CASES, "translate": translate},
    ).all()
    return {
        row.language: {
            "run": row.id,
            "at": row.finished_at,
            "scored": row.scored,
            "precision": round(100 * row.correct / row.sent, 1) if row.sent else None,
        }  # fmt: skip
        for row in rows
    }
