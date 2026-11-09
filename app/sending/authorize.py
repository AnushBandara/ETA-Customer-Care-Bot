"""The authorization transaction (design §12.2, MSG-05, REL-01).

Runs under the conversation lock. Every gate is checked against the current database state,
so an invalidation committed before this point always wins. A reply that passes is rendered
from the message's current version and marked `dispatching` before Meta is called.
"""

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.budget.blockers import active_blocker, pause_reason
from app.db.models.conversations import Conversation, Event
from app.db.models.decisions import Decision, OutboundMessage
from app.db.models.messages import Message, MessageVersion
from app.db.settings import get_int_setting
from app.messages.render import NoVariant, render
from app.routing.decide import attachment_reason
from app.sending.reconcile import hand_off, metadata

DEFAULT_DEADLINE = 300  # seconds (MSG-05)
MESSAGING_WINDOW = timedelta(hours=24)


@dataclass(frozen=True)
class Dispatch:
    """What the Send API call needs. The text may hold the customer's name: never log it."""

    outbound_id: int
    psid: str
    text: str
    quick_replies: list[dict]
    metadata: str


def authorize(session: Session, outbound: OutboundMessage) -> Dispatch | None:
    """Pass every gate and mark the reply `dispatching`, or end it and return None."""
    conv = session.get(Conversation, outbound.conversation_id, populate_existing=True)
    decision = session.get(Decision, outbound.decision_id)
    event = session.get(Event, decision.trigger_event_id)
    if decision.revision != conv.revision:
        outbound.status, decision.status = "cancelled", "superseded"  # the newer turn decides
        return None
    if conv.ownership != "bot":
        outbound.status, decision.status = "cancelled", "cancelled"  # staff took over
        return None
    reason = _gate(session, conv, event, outbound)
    if reason is None:
        message = session.get(Message, outbound.message_id)
        version = session.get(MessageVersion, message.current_version_id)
        try:
            rendered = render(version, outbound.language, conv.first_name)
        except NoVariant:
            reason = "NO_VARIANT"
    if reason is not None:
        hand_off(session, outbound, reason)
        return None
    outbound.status = "dispatching"
    outbound.message_version_id = version.id
    outbound.rendered_text, outbound.used_name = rendered.text, rendered.used_name
    outbound.quick_replies = rendered.quick_replies
    outbound.authorized_at = outbound.dispatched_at = session.scalar(select(func.now()))
    return Dispatch(
        outbound.id, conv.psid, rendered.text, rendered.quick_replies, metadata(outbound.id)
    )


def _gate(
    session: Session, conv: Conversation, event: Event, outbound: OutboundMessage
) -> str | None:
    """The handoff reason of the first gate that fails, or None."""
    if (blocker := active_blocker(session)) is not None:
        return pause_reason(blocker)
    status = session.scalar(select(Message.status).where(Message.id == outbound.message_id))
    if status != "enabled":
        return "MESSAGE_DISABLED"
    now = session.scalar(select(func.now()))
    deadline = get_int_setting(session, "reply_deadline_seconds", DEFAULT_DEADLINE)
    if now - event.meta_ts > timedelta(seconds=deadline):
        return "STALE_MESSAGE"
    if conv.last_inbound_at is None or now - conv.last_inbound_at >= MESSAGING_WINDOW:
        return "STALE_MESSAGE"
    if conv.pending_attachment:  # an attachment arrived: its handoff wins
        return attachment_reason(session, conv, event)
    return None
