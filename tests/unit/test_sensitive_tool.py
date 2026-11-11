"""app/tools/sensitive.py parsing, and the B2 draft list in seed/sensitive_terms.yaml."""

from pathlib import Path

import pytest
import yaml

from app.routing.normalize import normalize
from app.routing.sensitive import Term, match
from app.tools import sensitive

SEED = Path(__file__).parents[2] / "seed" / "sensitive_terms.yaml"
MESSAGES = Path(__file__).parents[2] / "seed" / "messages.yaml"
OPENER = "මේකෙන් සල්ලි හොයන්නේ කොහොමද?"  # the ad's opening question


def terms(doc) -> list[Term]:
    return [Term(r["normalized_term"], r["topic"]) for r in sensitive.parse(doc)]


def test_the_seed_list_parses_and_keeps_the_opener_routable():
    seed = terms(yaml.safe_load(SEED.read_text(encoding="utf-8")))
    assert len(seed) > 100
    assert match(normalize(OPENER), seed) is None  # the bare money word is gone
    assert match(normalize("meken salli hoyanne kohomada"), seed) is None
    # Money problems go to staff; how-to questions about money do not (2026-11-11).
    expected = {"සල්ලි දැම්මා තාම වැටුනේ නෑ නේ": "payment_problem",
                "salli damma thama watune na ne": "payment_problem",
                "receipt eka danna therenne na": "payment_problem",
                "සල්ලි ගන්න බැහැ": "payment_problem", "admin ekka katha karanna": "human",
                "wayasa kiyada": "age"}  # fmt: skip
    for text, topic in expected.items():
        assert match(normalize(text), seed) == topic, text
    for text in ("deposit karanne kohomada", "bank details", "withdraw karanne kohomada"):
        assert match(normalize(text), seed) is None, text


def test_no_seed_trigger_is_a_sensitive_term():
    """Sensitive terms are checked before triggers, so a trigger containing one never fires."""
    seed = terms(yaml.safe_load(SEED.read_text(encoding="utf-8")))
    catalog = yaml.safe_load(MESSAGES.read_text(encoding="utf-8"))
    phrases = [t["phrase"] for m in catalog["messages"] for t in m.get("triggers", [])]
    assert len(phrases) > 100
    caught = {p: match(normalize(p), seed) for p in phrases}
    assert {p: topic for p, topic in caught.items() if topic} == {}


def test_parse_normalizes_and_drops_duplicates():
    rows = sensitive.parse({"topics": {"human": {"any": ["  Admin ", "admin"], "en": "Human"}}})
    assert rows == [
        {"normalized_term": "admin", "topic": "human", "language": None},
        {"normalized_term": "human", "topic": "human", "language": "en"},
    ]


@pytest.mark.parametrize(
    ("doc", "message"),
    [(None, "needs a `topics` mapping"), ({"topics": {}}, "needs a `topics` mapping"),
     ({"topics": {"payment": {"any": ["pay"]}}}, "topic `human` is required"),
     ({"topics": {"human": {"any": ["x"]}, "Bad Topic": {"any": ["y"]}}}, "lowercase letters"),
     ({"topics": {"human": ["admin"]}}, "list terms under"),
     ({"topics": {"human": {"fr": ["x"]}}}, "human.fr: not any"),
     ({"topics": {"human": {"any": ["", "x" * 101, 5]}}}, "is empty or too long")],
)  # fmt: skip
def test_parse_refuses(doc, message):
    with pytest.raises(sensitive.InvalidTerms, match=message):
        sensitive.parse(doc)
