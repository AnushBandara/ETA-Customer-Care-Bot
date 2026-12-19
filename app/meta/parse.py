"""Meta webhook JSON to normalized events (design §7.2, MSG-01 to MSG-04).

Each `messaging` item is validated on its own, so one unknown shape is skipped without
losing the rest of the batch. Deliveries, reads, reactions, and other Pages are ignored.
"""

import hashlib
import logging
from collections.abc import Container
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

log = logging.getLogger(__name__)


class _Model(BaseModel):
    # Meta sends app_id and ad_id as numbers; ids are kept as strings (MSG-04).
    model_config = ConfigDict(extra="ignore", coerce_numbers_to_str=True)


class Party(_Model):
    id: str


class Referral(_Model):
    ref: str | None = None
    source: str | None = None
    type: str | None = None
    ad_id: str | None = None


class QuickReply(_Model):
    payload: str


class Attachment(_Model):
    type: str


class Message(_Model):
    mid: str
    text: str | None = None
    is_echo: bool = False
    app_id: str | None = None
    metadata: str | None = None
    quick_reply: QuickReply | None = None
    attachments: list[Attachment] = []
    referral: Referral | None = None


class Postback(_Model):
    mid: str | None = None
    title: str | None = None
    payload: str | None = None
    referral: Referral | None = None


class Messaging(_Model):
    sender: Party
    recipient: Party
    timestamp: int
    message: Message | None = None
    postback: Postback | None = None
    referral: Referral | None = None


class Entry(_Model):
    id: str
    messaging: list[dict[str, Any]] = []


class Body(_Model):
    object: Literal["page"]
    entry: list[Entry]


@dataclass(frozen=True)
class NormalizedEvent:
    page_id: str
    psid: str
    source_key: str  # mid, or a sha256 fingerprint
    kind: str  # text, attachment, quick_reply, postback, referral, echo_bot, ...
    direction: str  # in or out
    meta_ts: datetime
    actionable: bool
    text: str | None = None
    attachment_types: list[str] | None = None
    payload: str | None = None
    app_id: str | None = None
    mid: str | None = None
    echo_metadata: str | None = None
    referral: dict[str, Any] | None = None
    first_name: str | None = None  # Telegram only: sent with each message (§32.5)


def to_events(
    body: Any,
    page_ids: Container[str],
    app_id: str,
    ignored_echo_ids: frozenset[str] = frozenset(),
) -> list[NormalizedEvent]:
    """Normalize a webhook body. Entries of Pages not in `page_ids` are skipped (MSG-01).
    Raises ValueError if it is not a Page webhook."""
    try:
        parsed = Body.model_validate(body)
    except ValidationError as exc:
        raise ValueError("not a Page webhook body") from exc
    events = []
    for entry in parsed.entry:
        if entry.id not in page_ids:
            continue  # not a connected Page (MSG-01, §26.3)
        page_id = entry.id
        for raw in entry.messaging:
            try:
                item = Messaging.model_validate(raw)
            except ValidationError:
                log.warning("skipped a messaging item that failed validation")
                continue
            event = _normalize(item, page_id, app_id, ignored_echo_ids)
            if event is not None:
                events.append(event)
    return events


def _normalize(
    item: Messaging, page_id: str, app_id: str, ignored_echo_ids: frozenset[str]
) -> NormalizedEvent | None:
    ts = datetime.fromtimestamp(item.timestamp / 1000, UTC)
    message, postback = item.message, item.postback

    if message is not None and message.is_echo:
        if item.sender.id != page_id:
            return None
        if message.app_id == app_id:
            kind = "echo_bot"
        elif message.app_id in ignored_echo_ids:
            kind = "echo_other"
        else:
            kind = "echo_staff"
        return NormalizedEvent(
            page_id, item.recipient.id, message.mid, kind, "out", ts, False,
            text=message.text, app_id=message.app_id, mid=message.mid,
            echo_metadata=message.metadata,
        )  # fmt: skip

    if item.recipient.id != page_id:
        return None
    psid = item.sender.id
    referral = _referral(
        item.referral
        or (message.referral if message else None)
        or (postback.referral if postback else None),
        ts,
    )

    if message is not None:
        common = {"text": message.text, "mid": message.mid, "referral": referral}
        if message.quick_reply is not None:
            kind, extra = "quick_reply", {"payload": message.quick_reply.payload}
        elif message.attachments:
            kind, extra = "attachment", {"attachment_types": [a.type for a in message.attachments]}
        elif message.text:
            kind, extra = "text", {}
        else:
            kind = None  # nothing to answer; keep any referral below
        if kind is not None:
            return NormalizedEvent(
                page_id, psid, message.mid, kind, "in", ts, True, **common, **extra
            )

    if postback is not None:
        key = postback.mid or _fingerprint(
            page_id, psid, item.timestamp, "postback", postback.payload
        )
        return NormalizedEvent(
            page_id, psid, key, "postback", "in", ts, True,
            text=postback.title, payload=postback.payload, mid=postback.mid, referral=referral,
        )  # fmt: skip

    if referral is not None:
        ref = f"{referral.get('ref', '')}/{referral.get('ad_id', '')}"
        key = _fingerprint(page_id, psid, item.timestamp, "referral", ref)
        return NormalizedEvent(
            page_id, psid, key, "referral", "in", ts, False, payload=referral.get("ref"),
            referral=referral,
        )  # fmt: skip

    return None  # delivery, read, reaction, or another field we do not handle


def _referral(referral: Referral | None, ts: datetime) -> dict[str, Any] | None:
    if referral is None:
        return None
    return {**referral.model_dump(exclude_none=True), "at": ts.isoformat()}


def _fingerprint(page_id: str, psid: str, timestamp: int, kind: str, value: str | None) -> str:
    raw = f"{page_id}|{psid}|{timestamp}|{kind}|{value or ''}"
    return hashlib.sha256(raw.encode()).hexdigest()
