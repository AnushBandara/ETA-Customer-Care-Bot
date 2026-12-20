"""Telegram Bot API updates to normalized events (design §32.5, TG-01, TG-03).

One update arrives per webhook request. Only business messages and button taps of approved
connections become events; everything else is dropped without being saved.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.meta.parse import NormalizedEvent

PAGE_PREFIX = "tg:"  # a Telegram Page's id is "tg:<business account user id>" (§32.4)

# Content a customer can send that is not plain text: always handed to staff (§32.5).
MEDIA = (
    "photo", "video", "voice", "audio", "document", "sticker", "animation", "video_note",
    "location", "contact", "poll", "venue", "dice", "game", "story", "paid_media", "invoice",
    "checklist",
)  # fmt: skip
# Fields that describe a message rather than carry content. A text-less message with any
# other field is content Telegram added later: it goes to staff too, instead of being lost.
NOT_CONTENT = frozenset({
    "message_id", "message_thread_id", "date", "chat", "from", "sender_chat",
    "sender_boost_count", "sender_business_bot", "business_connection_id", "is_from_offline",
    "edit_date", "reply_to_message", "external_reply", "quote", "reply_to_story",
    "forward_origin", "is_topic_message", "is_automatic_forward", "via_bot",
    "has_protected_content", "media_group_id", "author_signature", "entities", "caption",
    "caption_entities", "link_preview_options", "effect_id", "show_caption_above_media",
    "reply_markup", "has_media_spoiler", "pinned_message", "message_auto_delete_timer_changed",
})  # fmt: skip


def is_telegram_page(page_id: str) -> bool:
    return page_id.startswith(PAGE_PREFIX)


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class User(_Model):
    id: int
    first_name: str | None = None
    last_name: str | None = None
    username: str | None = None


class Chat(_Model):
    id: int
    type: str


class Message(_Model):
    model_config = ConfigDict(extra="allow", populate_by_name=True)  # content fields vary

    message_id: int
    date: int
    chat: Chat
    sender: User | None = Field(None, alias="from")
    business_connection_id: str | None = None
    sender_business_bot: User | None = None
    text: str | None = None


class BusinessConnection(_Model):
    id: str
    user: User
    is_enabled: bool
    rights: dict[str, Any] = {}

    @property
    def account_name(self) -> str:
        name = " ".join(n for n in (self.user.first_name, self.user.last_name) if n)
        return name or str(self.user.id)


class CallbackQuery(_Model):
    id: str
    sender: User = Field(alias="from")
    data: str | None = None
    message: Message | None = None


class Update(_Model):
    update_id: int
    business_connection: BusinessConnection | None = None
    business_message: Message | None = None
    callback_query: CallbackQuery | None = None

    @property
    def connection_id(self) -> str | None:
        """The business connection a message or button tap came through."""
        if self.business_message is not None:
            return self.business_message.business_connection_id
        if self.callback_query is not None and self.callback_query.message is not None:
            return self.callback_query.message.business_connection_id
        return None


@dataclass(frozen=True)
class Approved:
    """An approved connection: the Page it feeds, and the account whose messages are staff's."""

    page_id: str
    user_id: int


def parse_update(body: Any) -> Update:
    """Raises ValueError if the body is not a Telegram update."""
    try:
        return Update.model_validate(body)
    except ValidationError as exc:
        raise ValueError("not a Telegram update") from exc


def to_event(update: Update, approved: dict[str, Approved]) -> NormalizedEvent | None:
    """The event for a business message or button tap of an approved connection, else None."""
    connection = approved.get(update.connection_id or "")
    if connection is None:
        return None  # unknown, waiting, or ignored connection: nothing is saved (§32.11)
    if update.business_message is not None:
        return _message(update.business_message, connection)
    return _callback(update.callback_query, connection)


def _message(message: Message, connection: Approved) -> NormalizedEvent | None:
    if message.chat.type != "private" or message.sender is None:
        return None
    chat = message.chat.id
    common = {
        "page_id": connection.page_id,
        "psid": str(chat),
        "source_key": f"tg:{chat}:{message.message_id}",
        "meta_ts": datetime.fromtimestamp(message.date, UTC),
        "text": message.text,
        "mid": str(message.message_id),
    }
    if message.sender_business_bot is not None:
        return NormalizedEvent(kind="echo_bot", direction="out", actionable=False, **common)
    if message.sender.id == connection.user_id:
        return NormalizedEvent(kind="echo_staff", direction="out", actionable=False, **common)
    if message.sender.id != chat:
        return None  # not the customer of this private chat
    extra = message.model_extra or {}
    types = [key for key in MEDIA if key in extra]
    if not types and not message.text:
        types = sorted(key for key in extra if key not in NOT_CONTENT)
    if types:
        kind, more = "attachment", {"attachment_types": types}
    elif message.text:
        kind, more = "text", {}
    else:
        return None  # a service message with no content
    return NormalizedEvent(
        kind=kind, direction="in", actionable=True, first_name=message.sender.first_name,
        **common, **more,
    )  # fmt: skip


def _callback(query: CallbackQuery | None, connection: Approved) -> NormalizedEvent | None:
    if query is None or query.message is None or not query.data:
        return None
    if query.message.chat.type != "private" or query.message.chat.id != query.sender.id:
        return None
    return NormalizedEvent(
        page_id=connection.page_id,
        psid=str(query.sender.id),
        source_key=f"tg:cb:{query.id}",
        kind="quick_reply",
        direction="in",
        meta_ts=datetime.now(UTC),  # a tap carries no time; it happens as it arrives
        actionable=True,
        payload=query.data,
        first_name=query.sender.first_name,
    )
