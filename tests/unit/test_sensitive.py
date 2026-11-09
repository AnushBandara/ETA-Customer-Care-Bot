"""Sensitive-term matching (design §9.3 step 2, plan S7.5)."""

import pytest

from app.routing.normalize import normalize
from app.routing.sensitive import Term, match

TERMS = (
    Term("bank transfer", "payment"),
    Term("refund", "refund"),
    Term("salli ganna", "withdrawal"),
    Term("මුදල් ආපසු", "refund"),
    Term("manusayek", "human"),
    Term("human", "human"),
)


@pytest.mark.parametrize(
    ("text", "topic"),
    [
        ("I want a refund", "refund"),
        ("REFUND???", "refund"),
        ("can I do a bank transfer", "payment"),
        ("mata salli ganna one", "withdrawal"),
        ("මට මුදල් ආපසු ඕනෙ", "refund"),
        ("manusayek ekka katha karanna one", "human"),
        ("talk to a human please", "human"),
        ("refunds", None),  # whole words only
        ("bank", None),  # every word of a phrase
        ("transfer bank", None),
        ("link eka ewanna", None),
        ("", None),
    ],
)
def test_match(text, topic):
    assert match(normalize(text), TERMS) == topic


def test_first_term_in_order_wins():
    # load_terms puts sensitive topics before "human", so this reports the refund.
    assert match("human refund", TERMS[1:2] + TERMS[5:]) == "refund"


def test_empty_term_never_matches():
    assert match("anything", (Term("", "payment"),)) is None
