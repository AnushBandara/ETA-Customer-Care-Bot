"""The decide handler (design §9.1, §9.3, §9.5, §10.4, requirements §4.1, RPL-03).

Phase 0, before the lock, asks the AI language detector where the Page uses one (§29.3).
Phase A runs the rules under the conversation lock with no network call. A turn ends in one
of: nothing to do (superseded, staff own it, before resume, or a language menu tap), a
silent handoff, a `selected` decision with a queued outbound message and a `send` job, or,
in live mode, an `awaiting_model` decision with a budget reservation.

Phase B calls the model with no lock and no open transaction. Phase C settles the cost,
then, under the lock, checks the turn is still current and acts on the model's choice.
The model is called at most once per turn: a job that finds its decision still
`awaiting_model` (a worker died during the call) keeps the cost uncertain and hands off.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.budget.blockers import paused
from app.budget.ledger import DEFAULT_MAX_OUTPUT_TOKENS, admit, settle
from app.config import get_settings
from app.db.models.budget import ModelAttempt
from app.db.models.conversations import Conversation, Event
from app.db.models.decisions import Decision, OutboundMessage
from app.db.models.jobs import Job
from app.db.models.messages import ButtonPayload, Message, MessageVersion
from app.db.models.pages import Page
from app.db.session import transaction
from app.db.settings import get_int_setting, reply_deadline
from app.fbweb import is_fbweb_page
from app.fbweb.taps import typed_button
from app.handoff.handoff import open_handoff
from app.jobs.celery_app import app
from app.jobs.claims import complete, create_job, retry_later
from app.jobs.locks import conversation_lock
from app.jobs.tasks import HANDLERS, call_after_commit, publish_after_commit
from app.pages import detection_scripts, prompt_languages
from app.routing import context, detect, model_client, shadow, translate
from app.routing.acceptance import judge, unsendable
from app.routing.language import Detection, Resolution, resolve
from app.routing.language import detect as detect_words
from app.routing.model_client import BUILTIN, Languages, ModelOutcome
from app.routing.normalize import normalize
from app.routing.sensitive import HUMAN, load_terms, match
from app.routing.triggers import AMBIGUOUS, find_trigger

log = logging.getLogger(__name__)

PAYLOAD_KINDS = ("quick_reply", "postback")
EVALUATION_MODES = {"rules": "rules_only", "rules+model": "live"}
LOCK_WAIT = 0.5  # seconds before retrying a busy conversation
MODEL_HANDOFF_REASONS = {
    "MODEL_HANDOFF": "NO_MATCH",
    "MODEL_WEAK": "NO_MATCH",
    "MODEL_INVALID": "MODEL_ERROR",
    "MODEL_TIMEOUT": "MODEL_ERROR",
    "MODEL_REJECTED": "MODEL_ERROR",
}


@dataclass(frozen=True)
class ModelCall:
    """Phase A's hand-over to phases B and C."""

    decision_id: int
    attempt_id: int | None  # None in evaluation: no live ledger entry
    request_id: uuid.UUID
    content: dict
    keys: list[str]
    max_tokens: int
    languages: Languages = BUILTIN  # the Page's, as the model sees them (§26.4)
    # Translate first (§28): whether to, and the translation's own ledger attempt (None in
    # evaluation) and request id.
    translate: bool = False
    translate_attempt_id: int | None = None
    translate_request_id: uuid.UUID | None = None


def handle_decide(job: Job) -> None:
    detected = detect.ask(job.ref_id)  # phase 0: a network call, so never under the lock
    if detected != "not_text":
        log.info("decide event %s: language %s", job.ref_id, detected)
    with transaction() as session:
        if not conversation_lock(session, job.conversation_id):
            retry_later(session, job, LOCK_WAIT, counts=False)
            return
        outcome = decide(session, job.ref_id)
        if not isinstance(outcome, ModelCall):
            complete(session, job)
    if isinstance(outcome, ModelCall):
        call = outcome
        result, _ = run_model(call, "live")  # phase B
        outcome = finish(job, call, result)
    log.info("decide event %s: %s", job.ref_id, outcome)  # ids and reason codes only


HANDLERS["decide"] = handle_decide


def run_model(call: ModelCall, purpose: str) -> tuple[ModelOutcome, int | None]:
    """Phase B, outside any lock: translate first where switched on (§28.4), then select.
    Returns the selection outcome and the translation's cost (None when there was none),
    so evaluation can count both calls."""
    content, translate_cost = call.content, None
    if call.translate:
        content, status, english = translate.english_content(
            call.content, call.keys, call.languages, purpose,
            call.translate_request_id or uuid.uuid4(), call.translate_attempt_id,
        )  # fmt: skip
        translate_cost = english.cost_micro
        if call.attempt_id is not None:  # live: staff see the English (evaluation keeps none)
            with transaction() as session:
                decision = session.get(Decision, call.decision_id)
                decision.translation_status = status
                if status == "ok":
                    decision.translation = english.translations[-1]
        if status == "budget_rejected":
            # The Gateway refused for budget or credit; settling the translation opened the
            # BUDGET blocker (live). No selection call: in evaluation the run stops as for a
            # refused selection; live the turn hands off when acting (BUDGET_PAUSED).
            if call.attempt_id is None:
                return ModelOutcome(status="budget_rejected"), translate_cost
            return ModelOutcome(status="rejected", tokens_in=0, tokens_out=0), translate_cost
    result = model_client.select(
        content, call.keys, purpose, call.request_id, call.max_tokens, call.languages
    )
    return result, translate_cost


def finish(job: Job, call: ModelCall, result: ModelOutcome) -> str:
    """Phase C. The cost is settled in its own transaction, so it is kept even if acting
    fails; a retry then finds the decision `awaiting_model` and hands off."""
    with transaction() as session:
        settle(
            session, call.attempt_id, result.attempt_outcome,
            result.cost_micro, result.tokens_in, result.tokens_out,
        )  # fmt: skip
    with transaction() as session:
        # Lock holders never wait on the network, so waiting here is short (design §8.5).
        conversation_lock(session, job.conversation_id, wait=True)
        outcome = act(session, call.decision_id, result)
        complete(session, job)
    return outcome


def decide(
    session: Session, event_id: int, evaluation: str | None = None, translate: bool = False
) -> "str | ModelCall":
    """Phase A for one event, in design §9.1 order. Returns a short outcome code, or the
    model call to make.

    `evaluation` ("rules" or "rules+model") is for app.evaluation.run_eval only, inside a
    transaction it rolls back: the route replaces MODE, and the live budget pause and ledger
    are skipped, since the evaluation key has its own budget (plan S17.3).
    """
    event = session.get(Event, event_id)
    if event is None:
        return "missing"
    decision = session.scalars(
        select(Decision).where(Decision.trigger_event_id == event.id)
    ).one_or_none()
    if decision is not None:
        if decision.status == "awaiting_model":
            return recover(session, decision)
        return "already_decided"
    conv = session.get(Conversation, event.conversation_id, populate_existing=True)
    if event.revision is None or event.revision < conv.revision:
        return "superseded"  # a newer turn has its own job (debounce); no decision row
    page = session.get(Page, conv.page_id)
    code = (event.payload or "").removeprefix("MENU:LANG:")
    if event.kind in PAYLOAD_KINDS and event.payload != code and code in page.languages:
        # A language choice only stores the language (LANG-03). It sends nothing, so no
        # gate applies, and staff are not asked to look at it.
        conv.language, conv.language_reason = code, "menu"
        return "language_menu"
    if conv.ownership == "human":
        return "human"  # staff own it: no decision
    if conv.bot_resume_after is not None and event.meta_ts <= conv.bot_resume_after:
        return "before_resume"  # backlog from before a return to bot (HND-02)

    turn = Turn(session, conv, event, page, evaluation, translate)
    if event.kind == "attachment" or conv.pending_attachment:
        return turn.handoff(attachment_reason(session, conv, event))
    if page.status != "active":
        return turn.handoff("MANUAL_PAUSE")  # a removed Page sends nothing (PAGE-04)
    if evaluation is None and (reason := paused(session, page.id)) is not None:
        return turn.handoff(reason)
    if session.scalar(select(func.now())) - event.meta_ts > reply_deadline(session):
        return turn.handoff("STALE_MESSAGE")

    if event.kind in PAYLOAD_KINDS:
        return turn.payload(event.payload or "")
    if is_fbweb_page(page.id) and (tap := typed_button(session, conv, event.text or "")):
        return turn.payload(tap)  # a typed list number or button words (plan §5.3)
    normalized = normalize(event.text or "")
    topic = match(normalized, load_terms(session))
    if topic is not None:
        return turn.handoff("HUMAN_REQUESTED" if topic == HUMAN else "SENSITIVE_TOPIC")
    found = find_trigger(
        session, page.id, normalized, turn.resolution.language, conv, event.meta_ts
    )
    if found == AMBIGUOUS:
        return turn.handoff("NO_MATCH")
    if found is not None:
        return turn.select("rule", found)
    if turn.detection.affirmation:
        return turn.handoff("NO_MATCH")  # a bare "ok" never goes to the model (LANG-02)
    return turn.model()


class Turn:
    """One customer turn being decided: its language and the ways it can end."""

    def __init__(self, session: Session, conv: Conversation, event: Event, page: Page,
                 evaluation: str | None = None, translate: bool = False):  # fmt: skip
        self.session, self.conv, self.event, self.page = session, conv, event, page
        self.evaluation = evaluation
        self.translate = translate  # evaluation only: translate every model turn (§28.6)
        detection = detect_words(event.text or "", detection_scripts(session, page))
        if detection.language not in page.languages and detection.confident:
            # Not a language of this Page: as if unclear (LANG-01).
            detection = Detection("unknown", False, detection.affirmation, "other_language")
        self.detection = detection
        if (
            event.kind == "text"
            and event.ai_language_status == "ok"
            and event.ai_language in page.languages
            and conv.language_reason != "menu"  # a menu choice wins (LANG-03)
        ):  # the AI detector's answer from phase 0 (§29.3): a clear turn
            resolution = Resolution(event.ai_language, "ai", event.ai_language != conv.language)
        else:
            resolution = resolve(detection, conv)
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
        if resolution.language is None and page.default_language in page.languages:
            # Nothing known yet: the Page's default, for this turn only (§31, LANG-06).
            resolution = Resolution(page.default_language, "default", False)
        self.resolution = resolution

    def payload(self, payload: str) -> str:
        """Button payloads go straight to their message, with every gate already passed."""
        if payload.startswith("BTN:"):
            return self.button(payload.removeprefix("BTN:"))
        if payload == "MENU:HUMAN":
            return self.handoff("HUMAN_REQUESTED")
        if payload == "GET_STARTED":
            key = self.page.start_message_key
            message_id = self.session.scalar(
                select(Message.id).where(Message.page_id == self.page.id, Message.key == key)
            )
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
            .where(
                ButtonPayload.page_id == self.page.id,
                ButtonPayload.payload == f"BTN:{button_id}",
            )
        )
        target = next((b["target_key"] for b in buttons or [] if b["button_id"] == button_id), None)
        if target is None:
            return self.handoff("NO_MATCH")  # unknown or stale (BTN-01)
        # Targets always exist: the editor checks them and messages are never deleted.
        message_id = self.session.scalar(
            select(Message.id).where(Message.page_id == self.page.id, Message.key == target)
        )
        return self.select("payload", message_id)  # MESSAGE_DISABLED if disabled

    def model(self) -> "str | ModelCall":
        """No rule matched: the model may choose, depending on MODE (plan S12.4)."""
        mode = EVALUATION_MODES.get(self.evaluation, get_settings().mode)
        # Live, the model is on only for the Page's model languages; an evaluation or shadow
        # mode tries all of the Page's languages, so a new one can be tested first (LANG-04).
        trial = self.evaluation is not None or mode == "shadow"
        allowed = self.page.languages if trial else self.page.model_languages
        language = self.resolution.language
        if mode == "rules_only" or not allowed or (language and language not in allowed):
            return self.handoff("NO_MATCH")  # rules only for this turn
        found = context.candidates(self.session, self.page.id)
        if not found:
            return self.handoff("NO_MATCH")  # nothing the model may choose
        if mode == "shadow":
            result = self.handoff("NO_MATCH")  # as a rules-only system would (design §10.5)
            decision_id = self.session.scalar(
                select(Decision.id).where(Decision.trigger_event_id == self.event.id)
            )
            call_after_commit(self.session, shadow.enqueue, decision_id)
            return result
        languages = prompt_languages(self.session, self.page)
        content = context.build(self.session, self.conv, self.event, found, languages)
        if content is None:
            return self.handoff("NO_MATCH")  # too long for the model's input limit
        max_tokens = get_int_setting(
            self.session, "model_max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS
        )
        keys = [c.key for c in found]
        if self.evaluation is not None:
            decision = self._decision("model", "awaiting_model")
            return ModelCall(
                decision.id, None, uuid.uuid4(), content, keys, max_tokens, languages,
                translate=self.translate,
            )  # fmt: skip
        attempt = admit(self.session, self.page.id)
        if attempt is None:
            return self.handoff("BUDGET_PAUSED")  # no budget for the call (BUD-03)
        decision = self._decision("model", "awaiting_model", model_attempt_id=attempt.id)
        attempt.decision_id = decision.id
        translation = None
        if language is not None and language in (self.page.translate_languages or ()):
            translation = admit(self.session, self.page.id, decision.id, task="translate")
            if translation is None:
                decision.translation_status = "no_budget"  # the original text it is (§28.4)
        return ModelCall(
            decision.id, attempt.id, attempt.request_id, content, keys, max_tokens, languages,
            translate=translation is not None,
            translate_attempt_id=translation.id if translation else None,
            translate_request_id=translation.request_id if translation else None,
        )  # fmt: skip

    def select(self, path: str, message_id: int) -> str:
        """Queue the message for sending (S9 renders and sends it), or hand off."""
        language = self.resolution.language
        if (reason := unsendable(self.session, message_id, language)) is not None:
            return self.handoff(reason)
        decision = self._decision(path, "selected", message_id=message_id)
        queue_reply(self.session, decision, message_id, language)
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


def queue_reply(session: Session, decision: Decision, message_id: int, language: str) -> None:
    """A queued outbound message and its send job, for a `selected` decision."""
    outbound = OutboundMessage(
        decision_id=decision.id,
        conversation_id=decision.conversation_id,
        message_id=message_id,
        language=language,
        status="queued",
    )
    session.add(outbound)
    session.flush()
    job_id = create_job(
        session, "send", "send", f"send:{outbound.id}", decision.conversation_id, outbound.id
    )
    publish_after_commit(session, job_id, "send")


def act(session: Session, decision_id: int, result: ModelOutcome, evaluation: bool = False) -> str:
    """Phase C under the lock: send the model's choice only if the turn is still current.
    In evaluation the live budget pause does not apply (see `decide`)."""
    decision = session.get(Decision, decision_id, populate_existing=True)
    if decision.status != "awaiting_model":
        return "model:cancelled"  # a handoff cancelled it, even if staff returned the chat
    conv = session.get(Conversation, decision.conversation_id, populate_existing=True)
    if conv.revision != decision.revision or conv.ownership != "bot":
        decision.status = "superseded"
        return "model:superseded"
    decision.suitability = result.suitability
    page = session.get(Page, conv.page_id)
    if not evaluation and (reason := paused(session, page.id)) is not None:
        return _model_handoff(session, conv, decision, reason)  # includes the cap just reached
    allowed = page.languages if evaluation else page.model_languages
    verdict = judge(session, result, decision.language, decision.language_reason, page.id, allowed)
    if verdict.reason is not None:
        return _model_handoff(session, conv, decision, verdict.reason)
    decision.status, decision.message_id = "selected", verdict.message_id
    decision.language, decision.language_reason = verdict.language, verdict.language_reason
    queue_reply(session, decision, verdict.message_id, verdict.language)
    return "selected:model"


def recover(session: Session, decision: Decision) -> str:
    """A worker died between phases A and C. The call may have been made and billed, so the
    cost stays uncertain, and the turn is not sent to the model again (RPL-03)."""
    settle(session, decision.model_attempt_id, "timeout")
    for attempt_id in session.scalars(  # a translation that was under way (§28.4)
        select(ModelAttempt.id).where(
            ModelAttempt.decision_id == decision.id, ModelAttempt.task == "translate",
            ModelAttempt.state == "reserved",
        )
    ):  # fmt: skip
        settle(session, attempt_id, "timeout")
    return act(session, decision.id, ModelOutcome(status="timeout"))


STUCK_AFTER = timedelta(minutes=2)  # far longer than phases A to C take


@app.task(ignore_result=True)
def resolve_stuck_model_turns() -> int:
    """Beat task: a model turn whose decide job is gone (failed or lost) goes to staff, with
    its cost kept uncertain. Without this the customer and staff would both wait forever."""
    live_job = exists().where(
        Job.kind == "decide",
        Job.ref_id == Decision.trigger_event_id,
        Job.status.in_(("pending", "claimed")),
    )
    with transaction() as session:
        stuck = session.execute(
            select(Decision.id, Decision.conversation_id).where(
                Decision.status == "awaiting_model",
                Decision.created_at < func.now() - STUCK_AFTER,
                ~live_job,
            )
        ).all()
    for decision_id, conversation_id in stuck:
        with transaction() as session:
            conversation_lock(session, conversation_id, wait=True)
            decision = session.get(Decision, decision_id, populate_existing=True)
            if decision.status == "awaiting_model":
                recover(session, decision)
    if stuck:
        log.warning("resolve_stuck_model_turns: %s", len(stuck))
    return len(stuck)


def _model_handoff(session: Session, conv: Conversation, decision: Decision, reason: str) -> str:
    open_handoff(session, conv, MODEL_HANDOFF_REASONS.get(reason, reason))
    decision.status, decision.handoff_reason = "handed_off", reason
    return f"model:handoff:{reason}"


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
