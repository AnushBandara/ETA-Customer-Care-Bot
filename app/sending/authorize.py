"""The authorization transaction (design §12.2, MSG-05, REL-01).

Runs under the conversation lock. Every gate is checked against the current database state,
so an invalidation committed before this point always wins. A reply that passes is rendered
from the message's current version and marked `dispatching` before Meta is called.
"""

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.budget.blockers import paused
from app.db.models.conversations import Conversation, Event
from app.db.models.decisions import Decision, OutboundMessage
from app.db.models.media import MediaFile
from app.db.models.messages import Message, MessageVersion
from app.db.models.pages import Page
from app.db.settings import reply_deadline
from app.fbweb import uses_graph
from app.messages.render import NoVariant, parts, render
from app.routing.decide import attachment_reason
from app.sending.media_upload import fresh
from app.sending.reconcile import hand_off, metadata

MESSAGING_WINDOW = timedelta(hours=24)


@dataclass(frozen=True)
class Dispatch:
    """What the Send API call needs. The text may hold the customer's name: never log it."""

    outbound_id: int
    page_id: str
    psid: str
    text: str
    quick_replies: list[dict]
    metadata: str
    # A reply with files (§27.4): the bubbles in order, each file with its attachment_id.
    parts: list[dict] | None = None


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
    message = session.get(Message, outbound.message_id, populate_existing=True)
    reason = _gate(session, conv, event, message)
    if reason is None:
        version = session.get(MessageVersion, message.current_version_id)
        try:
            rendered = render(version, outbound.language, conv.first_name)
        except NoVariant:
            reason = "NO_VARIANT"
    bubbles = None
    if reason is None and rendered.files:
        bubbles = _bubbles(session, conv.page_id, rendered)
        if bubbles is None:
            reason = "SEND_FAILED"  # a file has no saved copy at Meta (the upload failed)
    if reason is not None:
        hand_off(session, outbound, reason)
        return None
    outbound.status = "dispatching"
    if bubbles is not None:
        outbound.parts = [{k: v for k, v in b.items() if k != "attachment_id"} for b in bubbles]
    outbound.message_version_id = version.id
    outbound.rendered_text, outbound.used_name = rendered.text, rendered.used_name
    outbound.quick_replies = rendered.quick_replies
    outbound.authorized_at = outbound.dispatched_at = session.scalar(select(func.now()))
    return Dispatch(
        outbound.id, conv.page_id, conv.psid, rendered.text, rendered.quick_replies,
        metadata(outbound.id), bubbles,
    )  # fmt: skip


def _bubbles(session: Session, page_id: str, rendered) -> list[dict] | None:
    """The reply's bubbles with Meta's attachment ids, or None if a file has no usable copy."""
    kinds = dict(
        session.execute(
            select(MediaFile.id, MediaFile.kind).where(MediaFile.id.in_(rendered.files))
        ).all()
    )
    saved = fresh(session, page_id, list(rendered.files))
    # Only Meta API Pages need a saved copy: a Telegram file with no file_id yet is uploaded
    # by the send itself (§32.6); the browser attaches the file (§33).
    needs_copy = uses_graph(page_id)
    if any(i not in kinds or (needs_copy and i not in saved) for i in rendered.files):
        return None
    return [
        {**b, "attachment_id": saved.get(b["media_id"])} if b["type"] == "file" else b
        for b in parts(rendered, kinds)
    ]


def _gate(session: Session, conv: Conversation, event: Event, message: Message) -> str | None:
    """The handoff reason of the first gate that fails, or None."""
    if (reason := paused(session, conv.page_id)) is not None:
        return reason
    if session.scalar(select(Page.status).where(Page.id == conv.page_id)) != "active":
        return "MANUAL_PAUSE"  # the Page was removed after the reply was queued (PAGE-04)
    if message.status != "enabled":
        return "MESSAGE_DISABLED"
    now = session.scalar(select(func.now()))
    if now - event.meta_ts > reply_deadline(session):
        return "STALE_MESSAGE"
    if conv.last_inbound_at is None or now - conv.last_inbound_at >= MESSAGING_WINDOW:
        return "STALE_MESSAGE"
    if conv.pending_attachment:  # an attachment arrived: its handoff wins
        return attachment_reason(session, conv, event)
    return None
