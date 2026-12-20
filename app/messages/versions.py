"""Create, version, enable, disable, and archive predefined messages (design §11.2, MSG-CAT-02).

Every change runs in the caller's transaction and rebuilds that message's rows in the
`message_triggers` and `button_payloads` lookups, which hold rows only for enabled messages.
A transaction lock serializes catalog changes, so two admins cannot enable clashing triggers
at the same time. Rows are never deleted.
"""

from collections.abc import Mapping
from typing import Any

from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.orm import Session, aliased

from app.db.models.conversations import Conversation
from app.db.models.decisions import OutboundMessage
from app.db.models.messages import (
    AllowedLinkDomain,
    ButtonPayload,
    Message,
    MessageTrigger,
    MessageVersion,
)
from app.db.models.pages import Page
from app.db.models.system import AuditLog
from app.fbweb import is_fbweb_page
from app.handoff.handoff import open_handoff
from app.jobs.locks import conversation_lock
from app.messages import media
from app.messages.media import all_files, files_of
from app.messages.validate import KEY_RE, Catalog, Trigger, links, validate_version
from app.routing.normalize import normalize
from app.sending import media_upload
from app.telegram.parse import is_telegram_page

# Telegram's limit for a photo; larger pictures are refused on a Telegram Page (TG-06).
TELEGRAM_PICTURE_BYTES = 10 * 1024 * 1024
PICTURES = ("image/jpeg", "image/png")

CATALOG_LOCK = {
    "a": 7302,
    "b": 0,
}  # ponytail: one lock for all catalog edits; fine for a few admins
MAX_MESSAGE_NAME = 100  # staff-facing name
UNSENT = ("queued", "authorized")


class InvalidMessage(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def load_catalog(session: Session, page_id: str) -> Catalog:
    """One Page's keys, enabled triggers and button ids, and languages, plus the link
    domains, which every Page shares (PAGE-03)."""
    keys = session.scalars(
        select(Message.key).where(Message.page_id == page_id, Message.status != "archived")
    ).all()
    owner, after = aliased(Message), aliased(Message)
    triggers = session.execute(
        select(MessageTrigger.normalized_phrase, MessageTrigger.language, after.key, owner.key)
        .join(owner, owner.id == MessageTrigger.message_id)
        .outerjoin(after, after.id == MessageTrigger.after_message_id)
        .where(owner.page_id == page_id)
    ).all()
    buttons = session.execute(
        select(ButtonPayload.payload, Message.key)
        .join(Message, Message.id == ButtonPayload.message_id)
        .where(ButtonPayload.page_id == page_id)
    ).all()
    domains = session.scalars(select(AllowedLinkDomain.domain)).all()
    languages = session.scalar(select(Page.languages).where(Page.id == page_id)) or []
    return Catalog(
        keys=frozenset(keys),
        triggers=tuple(Trigger(*row) for row in triggers),
        button_ids={payload.removeprefix("BTN:"): key for payload, key in buttons},
        link_domains=frozenset(d.lower() for d in domains),
        languages=tuple(languages),
        numbered_list=is_fbweb_page(page_id),
    )


def create_message(session: Session, page_id: str, key: str, name: str, user_id: int) -> Message:
    """A new message of a Page, disabled and without a version yet. The key never changes."""
    lock_catalog(session)
    errors = []
    if session.get(Page, page_id) is None:
        errors.append(f"page: no Page {page_id}")
    if not isinstance(key, str) or not KEY_RE.fullmatch(key):
        errors.append("key: 2-50 capital letters, digits, or _, starting with a letter")
    elif (
        session.scalar(select(Message.id).where(Message.page_id == page_id, Message.key == key))
        is not None
    ):
        errors.append(f"key: {key} already exists on this Page (keys are never reused)")
    errors += _name_errors(name)
    if errors:
        raise InvalidMessage(errors)
    message = Message(
        page_id=page_id, key=key, name=name.strip(), status="disabled", created_by=user_id
    )
    session.add(message)
    session.flush()
    _audit(session, user_id, "message_create", message, {"key": key})
    return message


def save_version(session: Session, message_id: int, data: Mapping, user_id: int) -> MessageVersion:
    """Validate and store a new version (version = max + 1) and make it current.

    `data` holds description, model_available, variants, buttons, triggers, and optionally
    a new staff-facing name. Raises InvalidMessage with every problem found.
    """
    lock_catalog(session)
    message = _message(session, message_id)
    if message.status == "archived":
        raise InvalidMessage(["archived messages cannot change"])
    catalog = load_catalog(session, message.page_id)
    errors = validate_version(data, message.key, catalog)
    errors += _missing_files(session, data)
    if is_telegram_page(message.page_id):
        errors += _telegram_files(session, data)
    if "name" in data:
        errors += _name_errors(data["name"])
    if errors:
        raise InvalidMessage(errors)
    latest = session.scalar(
        select(func.max(MessageVersion.version)).where(MessageVersion.message_id == message.id)
    )
    number = (latest or 0) + 1
    version = MessageVersion(
        message_id=message.id, version=number, created_by=user_id, links=links(data),
        **clean(data, catalog.languages),
    )  # fmt: skip
    session.add(version)
    session.flush()
    message.current_version_id = version.id
    message.model_available = data.get("model_available", False)
    if "name" in data:
        message.name = data["name"].strip()
    _rebuild(session, message)
    media_upload.warm(session, message)
    _audit(session, user_id, "message_save", message, {"version": number})
    return version


def rename(session: Session, message_id: int, name: str, user_id: int) -> None:
    """Change the staff-facing name of a message that has no version to carry it."""
    lock_catalog(session)
    message = _message(session, message_id)
    errors = _name_errors(name)
    if message.status == "archived":
        errors.append("archived messages cannot change")
    if errors:
        raise InvalidMessage(errors)
    message.name = name.strip()
    _audit(session, user_id, "message_rename", message, {})


def enable(session: Session, message_id: int, user_id: int) -> None:
    """Enable the current version. It is checked again, because other messages may have
    taken its triggers or button ids while it was disabled."""
    lock_catalog(session)
    message = _message(session, message_id)
    if message.status == "archived":
        raise InvalidMessage(["archived messages cannot be enabled"])
    version = session.get(MessageVersion, message.current_version_id or 0)
    if version is None:
        raise InvalidMessage(["save a version before enabling"])
    catalog = load_catalog(session, message.page_id)
    errors = validate_version(as_data(message, version), message.key, catalog)
    if errors:
        raise InvalidMessage(errors)
    message.status = "enabled"
    _rebuild(session, message)
    media_upload.warm(session, message)
    _audit(session, user_id, "message_enable", message, {"version": version.version})


def disable(session: Session, message_id: int, user_id: int) -> int:
    """Disable the message, cancel its unsent replies, and hand those conversations to staff.

    Returns the number of conversations handed off.
    """
    lock_catalog(session)
    message = _message(session, message_id)
    if message.status == "archived":
        raise InvalidMessage(["archived messages are already off"])
    message.status = "disabled"
    _rebuild(session, message)
    conversations = session.scalars(
        select(OutboundMessage.conversation_id)
        .where(OutboundMessage.message_id == message.id, OutboundMessage.status.in_(UNSENT))
        .distinct()
        .order_by(OutboundMessage.conversation_id)  # a fixed lock order
    ).all()
    for conversation_id in conversations:
        conversation_lock(session, conversation_id, wait=True)
        conv = session.get(Conversation, conversation_id, populate_existing=True)
        # Cancels every unsent reply in the conversation, this message's included (§13.1).
        open_handoff(session, conv, "MESSAGE_DISABLED")
    _audit(session, user_id, "message_disable", message, {"handed_off": len(conversations)})
    return len(conversations)


def archive(session: Session, message_id: int, user_id: int) -> None:
    """Hide a disabled message for good. Its versions stay for history."""
    lock_catalog(session)
    message = _message(session, message_id)
    if message.status != "disabled":
        raise InvalidMessage(["disable the message before archiving it"])
    message.status = "archived"
    _rebuild(session, message)
    _audit(session, user_id, "message_archive", message, {})


def copy_message(session: Session, message_id: int, page_id: str, user_id: int) -> Message:
    """A disabled copy of a message on another Page, with the same key and current version
    (§26.7). Variants and button labels in languages the target Page does not use are left
    out. Raises InvalidMessage if the copy would not be valid there, for example when a
    button or trigger points at a message the target Page does not have yet."""
    source = _message(session, message_id)
    if source.page_id == page_id:
        raise InvalidMessage(["choose another Page"])
    copy = create_message(session, page_id, source.key, source.name, user_id)
    version = session.get(MessageVersion, source.current_version_id or 0)
    if version is not None:
        data = as_data(source, version)
        languages = load_catalog(session, page_id).languages
        data["variants"] = {k: v for k, v in data["variants"].items() if k in languages}
        data["buttons"] = [
            {**b, "labels": {k: v for k, v in b["labels"].items() if k in languages}}
            for b in data["buttons"]
        ]
        save_version(session, copy.id, data, user_id)
    _audit(session, user_id, "message_copy", copy, {"from": source.id})
    return copy


def clean(data: Mapping, languages: tuple[str, ...]) -> dict[str, Any]:
    """The stored form of a valid version: known fields only, in a fixed shape."""
    variants = {}
    for lang in languages:
        variant = data["variants"].get(lang) or {}
        text, files = (variant.get("text") or "").strip(), files_of(variant)
        if not text and not files:
            continue
        variants[lang] = {}
        if text:
            variants[lang]["text"] = variant["text"]
            if variant.get("text_no_name"):
                variants[lang]["text_no_name"] = variant["text_no_name"]
        if files:
            variants[lang]["files"] = files
    return {
        "description": data.get("description", "").strip(),
        "link_message": data.get("link_message", False),
        "files_first": data.get("files_first", False),
        "variants": variants,
        "buttons": [
            {
                "button_id": b["button_id"],
                "labels": {lang: b["labels"][lang].strip() for lang in variants},
                "target_key": b["target_key"],
            }
            for b in data.get("buttons", [])
        ],
        "triggers": [
            {
                "phrase": t["phrase"],
                "language": t.get("language"),
                "after_key": t.get("after_key"),
                "window_min": t.get("window_min"),
            }
            for t in data.get("triggers", [])
        ],
    }


def as_data(message: Message, version: MessageVersion) -> dict[str, Any]:
    """A stored version in the same shape save_version takes."""
    return {
        "name": message.name,
        "model_available": message.model_available,
        "description": version.description,
        "link_message": version.link_message,
        "files_first": version.files_first,
        "variants": version.variants,
        "buttons": version.buttons,
        "triggers": version.triggers,
    }


def _missing_files(session: Session, data: Mapping) -> list[str]:
    """Files the variants name that are not stored (a stale form or a hand-made file)."""
    variants = data.get("variants")
    if not isinstance(variants, Mapping):
        return []
    try:
        ids = all_files(variants)
        stored = media.known(session, (i for i in ids if isinstance(i, int)))
    except TypeError:
        return []  # validate_version already reports a bad file list
    return [f"files: file {i} is not stored" for i in ids if isinstance(i, int) and i not in stored]


def _telegram_files(session: Session, data: Mapping) -> list[str]:
    try:
        ids = [i for i in all_files(data.get("variants") or {}) if isinstance(i, int)]
    except (TypeError, AttributeError):
        return []  # validate_version already reports a bad file list
    return [
        f"files: {f.original_name} is a picture over 10 MB, which Telegram does not send"
        for f in media.known(session, ids).values()
        if f.content_type in PICTURES and f.size_bytes > TELEGRAM_PICTURE_BYTES
    ]


def _rebuild(session: Session, message: Message) -> None:
    session.execute(delete(MessageTrigger).where(MessageTrigger.message_id == message.id))
    session.execute(delete(ButtonPayload).where(ButtonPayload.message_id == message.id))
    if message.status != "enabled":
        return
    version = session.get(MessageVersion, message.current_version_id)
    after_keys = {t["after_key"] for t in version.triggers if t.get("after_key")}
    ids = dict(
        session.execute(
            select(Message.key, Message.id).where(
                Message.page_id == message.page_id, Message.key.in_(after_keys)
            )
        ).all()
    )
    # Keyed by the unique columns, so a phrase that normalizes twice to the same row is kept once.
    rows = {
        (normalize(t["phrase"]), t.get("language"), ids.get(t.get("after_key"))): t.get(
            "window_min"
        )
        for t in version.triggers
    }
    if rows:
        session.execute(
            insert(MessageTrigger),
            [
                {
                    "normalized_phrase": phrase,
                    "language": language,
                    "message_id": message.id,
                    "after_message_id": after_id,
                    "window_min": window,
                }
                for (phrase, language, after_id), window in rows.items()
            ],
        )
    if version.buttons:
        session.execute(
            insert(ButtonPayload),
            [
                {
                    "page_id": message.page_id,
                    "payload": f"BTN:{b['button_id']}",
                    "message_id": message.id,
                }
                for b in version.buttons
            ],
        )


def lock_catalog(session: Session) -> None:
    session.execute(text("SELECT pg_advisory_xact_lock(:a, :b)"), CATALOG_LOCK)


def _message(session: Session, message_id: int) -> Message:
    # No row lock: the catalog lock already serializes edits, and a FOR UPDATE here would
    # block handlers' foreign-key checks on this row while disable() waits for their lock.
    message = session.get(Message, message_id, populate_existing=True)
    if message is None:
        raise InvalidMessage([f"no message {message_id}"])
    return message


def _name_errors(name: Any) -> list[str]:
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= MAX_MESSAGE_NAME:
        return [f"name: 1-{MAX_MESSAGE_NAME} characters"]
    return []


def _audit(session: Session, user_id: int, action: str, message: Message, details: dict) -> None:
    session.add(
        AuditLog(
            actor_id=user_id,
            action=action,
            target_type="message",
            target_id=str(message.id),
            details=details,
        )
    )
