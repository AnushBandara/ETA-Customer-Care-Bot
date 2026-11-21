"""What the model sees: candidates and a short, redacted conversation (design §10.2, §10.3).

Customer turns are redacted text. Bot turns are message keys, never text. Staff messages,
names, PSIDs, and the page id are never included (RPL-03, NAME-02).
"""

import json
from dataclasses import dataclass
from math import ceil

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.budget.ledger import DEFAULT_MAX_INPUT_TOKENS
from app.db.models.conversations import Conversation, Event
from app.db.models.decisions import OutboundMessage
from app.db.models.messages import Message, MessageVersion
from app.db.settings import get_int_setting
from app.routing.model_client import BUILTIN, Languages, response_schema, system_prompt
from app.routing.redact import redact

DEFAULT_CONTEXT_TURNS = 4


@dataclass(frozen=True)
class Candidate:
    message_id: int
    key: str
    description: str


def estimate_tokens(text: str) -> int:
    """UTF-8 bytes ÷ 3: characters ÷ 3 for Latin text, one token per Sinhala letter.

    ponytail: an estimate, replace with the real tokenizer if step S21 shows drift.
    """
    return ceil(len(text.encode("utf-8")) / 3)


def estimate_request(content: dict, keys: list[str], languages: Languages = BUILTIN) -> int:
    """The input the Gateway bills: system prompt, user content, and the answer schema,
    which repeats every candidate key."""
    return estimate_tokens(
        system_prompt(languages)
        + json.dumps(content, ensure_ascii=False)
        + json.dumps(response_schema(keys, languages), ensure_ascii=False)
    )


def candidates(session: Session, page_id: str) -> list[Candidate]:
    """The Page's enabled, model-available messages with text or files in a language."""
    rows = session.execute(
        select(Message.id, Message.key, MessageVersion.description, MessageVersion.variants)
        .join(MessageVersion, MessageVersion.id == Message.current_version_id)
        .where(
            Message.page_id == page_id,
            Message.status == "enabled",
            Message.model_available.is_(True),
        )
        .order_by(Message.key)
    ).all()
    return [
        Candidate(r.id, r.key, r.description)
        for r in rows
        if any(
            (variant or {}).get("text") or (variant or {}).get("files")
            for variant in (r.variants or {}).values()
        )
    ]


def build(
    session: Session, conv: Conversation, event: Event, found: list[Candidate],
    languages: Languages = BUILTIN,
) -> dict | None:  # fmt: skip
    """The user content for the model, or None if even the latest turn alone is too long.

    Earlier turns are dropped from the oldest end until the estimated input fits (RPL-03).
    """
    max_input_tokens = get_int_setting(session, "model_max_input_tokens", DEFAULT_MAX_INPUT_TOKENS)
    context_turns = get_int_setting(session, "model_context_turns", DEFAULT_CONTEXT_TURNS)
    latest = {"from": "customer", "text": redact(event.text or "", conv.first_name)}
    content = {
        "known_language": conv.language,
        "turns": [*earlier_turns(session, conv, event, context_turns), latest],
        "candidates": [{"key": c.key, "description": c.description} for c in found],
    }
    return fit(content, [c.key for c in found], languages, max_input_tokens)


def fit(content: dict, keys: list[str], languages: Languages, max_input_tokens: int) -> dict | None:
    """Drop turns from the oldest end until the estimated input fits; None if even the
    latest turn alone is too long. Also used after a translation changed the texts (§28.4)."""
    content = {**content, "turns": list(content["turns"])}
    while estimate_request(content, keys, languages) > max_input_tokens:
        if len(content["turns"]) == 1:
            return None
        content["turns"].pop(0)
    return content


def earlier_turns(session: Session, conv: Conversation, event: Event, limit: int) -> list[dict]:
    """Up to `limit` turns before this event, oldest first: customer text and bot replies."""
    if limit <= 0:
        return []
    customer = session.execute(
        select(Event.meta_ts, Event.text)
        .where(
            Event.conversation_id == conv.id,
            Event.direction == "in",
            Event.kind == "text",
            Event.text.is_not(None),
            Event.id != event.id,
            Event.meta_ts <= event.meta_ts,
        )
        .order_by(Event.meta_ts.desc(), Event.id.desc())
        .limit(limit)
    ).all()
    bot = session.execute(
        select(OutboundMessage.accepted_at, Message.key)
        .join(Message, Message.id == OutboundMessage.message_id)
        .where(
            OutboundMessage.conversation_id == conv.id,
            OutboundMessage.status == "sent",
            OutboundMessage.accepted_at <= event.meta_ts,
        )
        .order_by(OutboundMessage.accepted_at.desc())
        .limit(limit)
    ).all()
    turns = [
        (at, {"from": "customer", "text": redact(text, conv.first_name)}) for at, text in customer
    ]
    turns += [(at, {"from": "bot", "message_key": key}) for at, key in bot]
    turns.sort(key=lambda turn: turn[0])  # stable: equal times keep customer first
    return [turn for _, turn in turns[-limit:]]
