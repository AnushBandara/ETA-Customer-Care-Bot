"""Sensitive-term matching (design §9.3 step 2).

Terms are stored normalized (design §9.2). The caller loads them once per task with
load_terms() and passes them to match() for each text.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models.messages import SensitiveTerm

HUMAN = "human"  # explicit requests for a person: HUMAN_REQUESTED, not SENSITIVE_TOPIC


@dataclass(frozen=True)
class Term:
    phrase: str  # normalized, one or more words
    topic: str


def load_terms(session: Session) -> tuple[Term, ...]:
    """All terms, sensitive topics before `human`, longer phrases first, so a text with both
    a payment question and "talk to a person" is reported as the payment question."""
    rows = session.execute(
        select(SensitiveTerm.normalized_term, SensitiveTerm.topic).order_by(
            SensitiveTerm.topic == HUMAN,
            func.length(SensitiveTerm.normalized_term).desc(),
            SensitiveTerm.normalized_term,
        )
    ).all()
    return tuple(Term(*row) for row in rows)


def match(normalized: str, terms: Iterable[Term]) -> str | None:
    """The topic of the first term found as whole words in normalized text, or None."""
    padded = f" {normalized} "
    for term in terms:
        if term.phrase and f" {term.phrase} " in padded:
            return term.topic
    return None
