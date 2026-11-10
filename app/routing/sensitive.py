"""Sensitive-term matching (design §9.3 step 2).

Terms are stored normalized (design §9.2). The caller loads them once per task with
load_terms() and passes them to match() for each text.

MONEY_MENTIONS_TO_STAFF=true adds the plain words for money, so any message that mentions
money goes to staff. It is off by default: the ad's opening question mentions money, so
with it on, every new customer goes to staff (design §24, S17).
"""

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models.messages import SensitiveTerm
from app.routing.normalize import normalize

# Any mention of money, when MONEY_MENTIONS_TO_STAFF is on.
MONEY = "payment"
MONEY_WORDS = ("salli", "mudal", "money", "සල්ලි", "මුදල්")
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
    terms = [Term(*row) for row in rows]
    if get_settings().money_mentions_to_staff:
        # Before the `human` terms, like every sensitive topic.
        first_human = next((i for i, t in enumerate(terms) if t.topic == HUMAN), len(terms))
        terms[first_human:first_human] = [Term(normalize(w), MONEY) for w in MONEY_WORDS]
    return tuple(terms)


def match(normalized: str, terms: Iterable[Term]) -> str | None:
    """The topic of the first term found as whole words in normalized text, or None."""
    padded = f" {normalized} "
    for term in terms:
        if term.phrase and f" {term.phrase} " in padded:
            return term.topic
    return None
