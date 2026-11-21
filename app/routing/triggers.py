"""Exact trigger lookup (design §9.3 step 3).

`message_triggers` holds rows only for enabled messages (design §6.2), so a disabled message
never matches.
"""

from datetime import datetime
from typing import Any, Literal

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.db.models.messages import Message, MessageTrigger

AMBIGUOUS: Literal["ambiguous"] = "ambiguous"


def find_trigger(
    session: Session, page_id: str, normalized: str, language: str | None, conv: Any,
    at: datetime,
) -> int | Literal["ambiguous"] | None:  # fmt: skip
    """The Page's message a normalized text triggers, AMBIGUOUS if it triggers several (the
    caller hands off with NO_MATCH), or None.

    A language-specific trigger matches only that language; with no language, only triggers
    for any language match. A context trigger matches only when the bot's last message was
    its `after` message, sent before `at` (the customer's message time) and at most
    `window_min` minutes earlier.
    """
    if not normalized:
        return None
    context = [MessageTrigger.after_message_id.is_(None)]
    last, sent = conv.last_bot_message_id, conv.last_bot_sent_at
    if last is not None and sent is not None and sent <= at:
        minutes = (at - sent).total_seconds() / 60
        context.append(
            and_(
                MessageTrigger.after_message_id == last,
                or_(MessageTrigger.window_min.is_(None), MessageTrigger.window_min >= minutes),
            )
        )
    ids = session.scalars(
        select(MessageTrigger.message_id)
        .join(Message, Message.id == MessageTrigger.message_id)
        .where(
            Message.page_id == page_id,
            MessageTrigger.normalized_phrase == normalized,
            or_(MessageTrigger.language.is_(None), MessageTrigger.language == language),
            or_(*context),
        )
        .distinct()
    ).all()
    if len(ids) > 1:
        return AMBIGUOUS
    return ids[0] if ids else None
