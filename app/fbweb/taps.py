"""A typed number or button's words counts as a tap on a browser Page (plan §5.3).

Business Suite cannot show buttons, so they go out as a numbered list. The answer is
checked against the buttons of the last reply the bot sent in this chat.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.conversations import Conversation
from app.db.models.decisions import OutboundMessage
from app.db.models.messages import MessageVersion
from app.routing.normalize import normalize


def typed_button(session: Session, conv: Conversation, text: str) -> str | None:
    """`BTN:<id>` when the text is only a list number (`2`, `2.`) or exactly one button's
    words in any language of the version sent; otherwise None (normal text)."""
    if conv.last_bot_message_id is None:
        return None
    sent = session.scalars(
        select(OutboundMessage)
        .where(
            OutboundMessage.conversation_id == conv.id,
            OutboundMessage.message_id == conv.last_bot_message_id,
            OutboundMessage.status == "sent",
        )
        .order_by(OutboundMessage.id.desc())
        .limit(1)
    ).first()
    if sent is None or not sent.quick_replies:
        return None
    typed = normalize(text)
    if not typed:  # only emoji or punctuation: never a tap (S30.10 review)
        return None
    if typed.isdecimal() and typed.isascii():  # "²" or "①" are not list numbers
        n = int(typed)
        return sent.quick_replies[n - 1]["payload"] if 1 <= n <= len(sent.quick_replies) else None
    shown = {r["payload"] for r in sent.quick_replies}
    buttons = session.scalar(
        select(MessageVersion.buttons).where(MessageVersion.id == sent.message_version_id)
    )
    found = {
        f"BTN:{b['button_id']}"
        for b in buttons or []
        if f"BTN:{b['button_id']}" in shown
        and any(normalize(label) == typed for label in b["labels"].values() if label)
    }
    return found.pop() if len(found) == 1 else None
