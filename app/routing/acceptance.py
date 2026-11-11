"""Which model answers may be sent (design §10.4, RPL-03).

Read only, so the live decide handler and shadow evaluation judge answers the same way.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.messages import Message, MessageVersion
from app.db.settings import get_setting
from app.messages.validate import LANGUAGES
from app.routing.model_client import HANDOFF, ModelOutcome

SUITABILITY_RANK = {"low": 0, "medium": 1, "high": 2}
# Decision reasons for a model turn that goes to staff, and the HND-01 reason (§10.4).
STATUS_REASONS = {
    "invalid": "MODEL_INVALID",
    "timeout": "MODEL_TIMEOUT",
    "rejected": "MODEL_REJECTED",
    "budget_rejected": "MODEL_REJECTED",
}


def unsendable(session: Session, message_id: int, language: str | None) -> str | None:
    """Why this message cannot be sent in this language, or None."""
    if language is None:
        return "LANGUAGE_UNCLEAR"
    row = session.execute(
        select(Message.status, MessageVersion.variants)
        .join(MessageVersion, Message.current_version_id == MessageVersion.id)
        .where(Message.id == message_id)
    ).one_or_none()
    if row is None or row.status != "enabled":
        return "MESSAGE_DISABLED"
    if not (row.variants.get(language) or {}).get("text"):
        return "NO_VARIANT"  # design §9.5
    return None


@dataclass(frozen=True)
class Judgement:
    """What the model's answer allows: a message to send, or the reason it goes to staff."""

    reason: str | None
    message_id: int | None = None
    language: str | None = None
    language_reason: str | None = None


def judge(session: Session, result: ModelOutcome, rule_language: str | None,
          rule_reason: str | None) -> Judgement:  # fmt: skip
    """Design §10.4 acceptance. Read only, so shadow evaluation uses it too."""
    if result.status != "ok":
        return Judgement(STATUS_REASONS[result.status])
    if result.choice == HANDOFF:
        return Judgement("MODEL_HANDOFF")
    minimum = get_setting(session, "model_suitability_min", "high")
    if SUITABILITY_RANK[result.suitability] < SUITABILITY_RANK.get(minimum, 2):
        return Judgement("MODEL_WEAK")
    message = session.execute(
        select(Message.id, Message.model_available).where(Message.key == result.choice)
    ).one_or_none()
    if message is None or not message.model_available:
        return Judgement("MODEL_INVALID")  # no longer a candidate
    # Any rule language wins: a clear detection, the menu, or the conversation's language
    # (LANG-02, LANG-03). The model's language fills in only where the rules had nothing
    # (design §9.4). S21: the model called short Sinhala turns English.
    if rule_language is not None or result.language not in LANGUAGES:
        language, reason = rule_language, rule_reason
    else:
        language, reason = result.language, "model"
    if (problem := unsendable(session, message.id, language)) is not None:
        return Judgement(problem, message.id, language, reason)
    return Judgement(None, message.id, language, reason)
