"""Minimal live rows for tests that run in a transaction they roll back: a conversation
with events, decisions, and outbound messages (alert rules, purge, restore)."""

import uuid
from datetime import datetime

from app.db.models.conversations import Conversation, Event
from app.db.models.decisions import Decision, OutboundMessage
from app.db.models.pages import Page
from app.db.models.users import User
from app.messages import versions

PAGE = "rows-page"


class Rows:
    def __init__(self, session, psid: str = "p1", **conversation):
        self.session = session
        user = User(email=f"{uuid.uuid4()}@rows.test", name="A", role="admin", password_hash="x")
        session.add(user)
        session.flush()
        key = f"T_ROWS_{uuid.uuid4().hex[:8].upper()}"
        session.merge(Page(id=PAGE, name="Rows", status="active"))
        session.flush()
        self.message_id = versions.create_message(session, PAGE, key, "Rows", user.id).id
        self.conv = Conversation(page_id=PAGE, psid=psid, **conversation)
        session.add(self.conv)
        session.flush()

    def event(self, received_at: datetime, **fields) -> Event:
        values = {"kind": "text", "direction": "in", **fields}
        event = Event(
            page_id=PAGE, source_key=str(uuid.uuid4()), conversation_id=self.conv.id,
            meta_ts=received_at, received_at=received_at, **values,
        )  # fmt: skip
        self.session.add(event)
        self.session.flush()
        return event

    def outbound(self, status: str, at: datetime, **fields) -> OutboundMessage:
        decision = Decision(
            conversation_id=self.conv.id, trigger_event_id=self.event(at).id, revision=1,
            path="rule", status="sent", created_at=at,
        )  # fmt: skip
        self.session.add(decision)
        self.session.flush()
        out = OutboundMessage(
            decision_id=decision.id, conversation_id=self.conv.id, message_id=self.message_id,
            status=status, dispatched_at=at, **fields,
        )  # fmt: skip
        self.session.add(out)
        self.session.flush()
        return out
