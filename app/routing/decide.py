"""The decide handler, phase A: rules only (design §9.1, §9.3, §9.5, requirements §4.1).

Runs under the conversation lock with no network call. A turn ends in one of: nothing to do
(superseded, staff own it, before resume, or a language menu tap), a silent handoff, or a
`selected` decision with a queued outbound message and a `send` job.

The model (phases B and C) arrives in S12. Until then a turn that would need the model is
handed to staff with NO_MATCH.
"""

import logging
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models.budget import AutomationBlocker
from app.db.models.conversations import Conversation, Event
from app.db.models.decisions import Decision, OutboundMessage
from app.db.models.jobs import Job
from app.db.models.messages import ButtonPayload, Message, MessageVersion
from app.db.session import transaction
from app.db.settings import get_int_setting, get_setting
from app.handoff.handoff import open_handoff
from app.jobs.claims import complete, create_job, retry_later
from app.jobs.locks import conversation_lock
from app.jobs.tasks import HANDLERS, publish_after_commit
from app.messages.validate import LANGUAGES
from app.routing.language import Detection, Resolution, detect, resolve
from app.routing.normalize import normalize
from app.routing.sensitive import HUMAN, load_terms, match
from app.routing.triggers import AMBIGUOUS, find_trigger

log = logging.getLogger(__name__)

PAYLOAD_KINDS = ("quick_reply", "postback")
LOCK_WAIT = 0.5  # seconds before retrying a busy conversation
DEFAULT_DEADLINE = 300  # seconds (MSG-05)
# Blockers about money hand off as BUDGET_PAUSED; the rest as MANUAL_PAUSE.
BUDGET_BLOCKERS = frozenset({"NO_CAP", "BUDGET", "LEDGER_DRIFT"})


def handle_decide(job: Job) -> None:
    with transaction() as session:
        if not conversation_lock(session, job.conversation_id):
            retry_later(session, job, LOCK_WAIT, counts=False)
            return
        outcome = decide(session, job.ref_id)
        complete(session, job)
    log.info("decide event %s: %s", job.ref_id, outcome)  # ids and reason codes only


HANDLERS["decide"] = handle_decide


def decide(session: Session, event_id: int) -> str:
    """Phase A for one event, in design §9.1 order. Returns a short outcome code."""
    event = session.get(Event, event_id)
    if event is None:
        return "missing"
    if session.scalar(select(Decision.id).where(Decision.trigger_event_id == event.id)):
        return "already_decided"
    conv = session.get(Conversation, event.conversation_id, populate_existing=True)
    if event.revision is None or event.revision < conv.revision:
        return "superseded"  # a newer turn has its own job (debounce); no decision row
    code = (event.payload or "").removeprefix("MENU:LANG:")
    if event.kind in PAYLOAD_KINDS and event.payload != code and code in LANGUAGES:
        # A language choice only stores the language (LANG-03). It sends nothing, so no
        # gate applies, and staff are not asked to look at it.
        conv.language, conv.language_reason = code, "menu"
        return "language_menu"
    if conv.ownership == "human":
        return "human"  # staff own it: no decision
    if conv.bot_resume_after is not None and event.meta_ts <= conv.bot_resume_after:
        return "before_resume"  # backlog from before a return to bot (HND-02)

    turn = Turn(session, conv, event)
    if event.kind == "attachment" or conv.pending_attachment:
        return turn.handoff(attachment_reason(session, conv, event))
    blocker = session.scalar(
        select(AutomationBlocker.kind)
        .where(AutomationBlocker.resolved_at.is_(None))
        .order_by(AutomationBlocker.started_at)
        .limit(1)
    )
    if blocker is not None:
        return turn.handoff("BUDGET_PAUSED" if blocker in BUDGET_BLOCKERS else "MANUAL_PAUSE")
    deadline = timedelta(
        seconds=get_int_setting(session, "reply_deadline_seconds", DEFAULT_DEADLINE)
    )
    if session.scalar(select(func.now())) - event.meta_ts > deadline:
        return turn.handoff("STALE_MESSAGE")

    if event.kind in PAYLOAD_KINDS:
        return turn.payload(event.payload or "")
    normalized = normalize(event.text or "")
    topic = match(normalized, load_terms(session))
    if topic is not None:
        return turn.handoff("HUMAN_REQUESTED" if topic == HUMAN else "SENSITIVE_TOPIC")
    found = find_trigger(session, normalized, turn.resolution.language, conv, event.meta_ts)
    if found == AMBIGUOUS:
        return turn.handoff("NO_MATCH")
    if found is not None:
        return turn.select("rule", found)
    if turn.detection.affirmation:
        return turn.handoff("NO_MATCH")  # a bare "ok" never goes to the model (LANG-02)
    # S12: the model chooses here (phases B and C). Until then, staff take the turn.
    return turn.handoff("NO_MATCH")


class Turn:
    """One customer turn being decided: its language and the ways it can end."""

    def __init__(self, session: Session, conv: Conversation, event: Event):
        self.session, self.conv, self.event = session, conv, event
        self.detection = detect(event.text or "")
        resolution = resolve(self.detection, conv)
        if event.kind in PAYLOAD_KINDS:
            # A tapped label is not the customer's writing: it never changes the remembered
            # language, and a known language wins. Without one, the label's language is used
            # for this reply only. Meta shows Get Started in the user's Facebook language,
            # so it is a fair signal for a new customer.
            if conv.language is not None:
                resolution = resolve(Detection("unknown", False, False, "label"), conv)
            else:
                resolution = Resolution(resolution.language, "button", False)
        elif resolution.remember:  # a clear turn in another language (LANG-02)
            conv.language, conv.language_reason = resolution.language, "detected"
        self.resolution = resolution

    def payload(self, payload: str) -> str:
        """Button payloads go straight to their message, with every gate already passed."""
        if payload.startswith("BTN:"):
            return self.button(payload.removeprefix("BTN:"))
        if payload == "MENU:HUMAN":
            return self.handoff("HUMAN_REQUESTED")
        if payload == "GET_STARTED":
            key = get_setting(self.session, "start_message_key")
            message_id = self.session.scalar(select(Message.id).where(Message.key == key))
            if message_id is not None:
                return self.select("payload", message_id)  # MESSAGE_DISABLED if disabled
        return self.handoff("NO_MATCH")  # unknown payload or no start message

    def button(self, button_id: str) -> str:
        """A button belongs to an enabled message and points at a target message.

        `button_payloads` maps the payload to the owning message, so only buttons of enabled
        messages are known. The target comes from the owner's current version.
        """
        buttons = self.session.scalar(
            select(MessageVersion.buttons)
            .join(Message, Message.current_version_id == MessageVersion.id)
            .join(ButtonPayload, ButtonPayload.message_id == Message.id)
            .where(ButtonPayload.payload == f"BTN:{button_id}")
        )
        target = next((b["target_key"] for b in buttons or [] if b["button_id"] == button_id), None)
        if target is None:
            return self.handoff("NO_MATCH")  # unknown or stale (BTN-01)
        # Targets always exist: the editor checks them and messages are never deleted.
        message_id = self.session.scalar(select(Message.id).where(Message.key == target))
        return self.select("payload", message_id)  # MESSAGE_DISABLED if disabled

    def select(self, path: str, message_id: int) -> str:
        """Queue the message for sending (S9 renders and sends it), or hand off."""
        language = self.resolution.language
        if language is None:
            return self.handoff("LANGUAGE_UNCLEAR")
        row = self.session.execute(
            select(Message.status, MessageVersion.variants)
            .join(MessageVersion, Message.current_version_id == MessageVersion.id)
            .where(Message.id == message_id)
        ).one_or_none()
        if row is None or row.status != "enabled":
            return self.handoff("MESSAGE_DISABLED")
        if not (row.variants.get(language) or {}).get("text"):
            return self.handoff("NO_VARIANT")  # design §9.5
        decision = self._decision(path, "selected", message_id=message_id)
        outbound = OutboundMessage(
            decision_id=decision.id,
            conversation_id=self.conv.id,
            message_id=message_id,
            language=language,
            status="queued",
        )
        self.session.add(outbound)
        self.session.flush()
        job_id = create_job(
            self.session, "send", "send", f"send:{outbound.id}", self.conv.id, outbound.id
        )
        publish_after_commit(self.session, job_id, "send")
        return f"selected:{path}"

    def handoff(self, reason: str) -> str:
        """Silent: staff take over and the customer is sent nothing (HND-01)."""
        open_handoff(self.session, self.conv, reason)
        self._decision("handoff", "handed_off", handoff_reason=reason)
        return f"handoff:{reason}"

    def _decision(self, path: str, status: str, **fields) -> Decision:
        decision = Decision(
            conversation_id=self.conv.id,
            trigger_event_id=self.event.id,
            revision=self.event.revision,
            path=path,
            status=status,
            language=self.resolution.language,
            language_reason=self.resolution.reason,
            **fields,
        )
        self.session.add(decision)
        self.session.flush()
        return decision


def attachment_reason(session: Session, conv: Conversation, event: Event) -> str:
    """IMAGE, VOICE, or UNSUPPORTED_ATTACHMENT, from this event or the pending attachment."""
    types = event.attachment_types
    if event.kind != "attachment":
        types = session.scalar(
            select(Event.attachment_types)
            .where(Event.conversation_id == conv.id, Event.kind == "attachment")
            .order_by(Event.meta_ts.desc(), Event.id.desc())
            .limit(1)
        )
    kinds = set(types or [])
    if "audio" in kinds:
        return "VOICE"
    if kinds and kinds <= {"image"}:
        return "IMAGE"
    return "UNSUPPORTED_ATTACHMENT"
