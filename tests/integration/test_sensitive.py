"""Sensitive terms from the database (plan S7.5), and the S1 seed note."""

import pytest
from sqlalchemy import text

from app.db.session import get_engine, transaction
from app.routing.normalize import normalize
from app.routing.sensitive import HUMAN, load_terms, match


def sql(statement: str, **params):
    with get_engine().begin() as conn:
        return conn.execute(text(statement), params)


@pytest.fixture
def extra_terms():
    sql(
        "INSERT INTO sensitive_terms (normalized_term, topic) VALUES "
        "('zz help me now', 'human'), ('zz pay', 'payment')"
    )
    yield
    sql("DELETE FROM sensitive_terms WHERE normalized_term LIKE 'zz %'")


def test_seed_terms_are_stored_normalized():
    # S1 froze a copy of normalize() in the seed migration. They must agree.
    terms = sql("SELECT normalized_term FROM sensitive_terms").scalars().all()
    assert terms
    assert [t for t in terms if normalize(t) != t] == []


def test_load_terms_puts_sensitive_topics_first(extra_terms):
    with transaction() as session:
        terms = load_terms(session)
    topics = [t.topic for t in terms]
    first_human = topics.index(HUMAN)
    assert HUMAN not in topics[:first_human] and set(topics[first_human:]) == {HUMAN}
    # Within a group, longer phrases come first.
    humans = [t.phrase for t in terms if t.topic == HUMAN]
    assert [len(p) for p in humans] == sorted((len(p) for p in humans), reverse=True)
    assert match("zz pay zz help me now", terms) == "payment"
    assert match("zz help me now", terms) == HUMAN


@pytest.mark.parametrize("on", [False, True])
def test_the_money_switch(monkeypatch, on):
    """MONEY_MENTIONS_TO_STAFF adds the plain money words (design §24, S17)."""
    from app.config import get_settings
    from app.routing.sensitive import MONEY

    monkeypatch.setattr(get_settings(), "money_mentions_to_staff", on)
    with transaction() as session:
        session.execute(text("DELETE FROM sensitive_terms WHERE normalized_term IN "
                             "('salli', 'සල්ලි', 'මුදල්', 'money', 'mudal')"))  # fmt: skip
        terms = load_terms(session)
        session.rollback()
    for text_ in ("මේකෙන් සල්ලි හොයන්නේ කොහොමද?", "how to make money", "mudal hoyanne"):
        assert match(normalize(text_), terms) == (MONEY if on else None), text_
    if on:  # a sensitive topic wins over a request for a person, as always
        assert match(normalize("admin salli danne kohomada"), terms) == MONEY
