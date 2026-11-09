"""Seed values in migration 0002, checked without a database."""

import importlib.util
import string
import unicodedata
from pathlib import Path

import pytest

PATH = Path(__file__).parents[2] / "migrations" / "versions" / "0002_seed.py"
spec = importlib.util.spec_from_file_location("seed_0002", PATH)
seed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed)

TOPICS = {
    "human", "payment", "deposit", "withdrawal", "refund", "complaint", "fraud",
    "account_security", "age",
}  # fmt: skip


def test_settings_match_design_defaults():
    assert seed.SETTINGS == {
        "reply_deadline_seconds": 300,
        "debounce_ms": 1500,
        "model_suitability_min": "high",
        "model_context_turns": 4,
        "model_max_input_tokens": 1500,
        "model_max_output_tokens": 60,
        "review_mode": "all",
        "review_sample_percent": 20,
        "near_cap_warning_percent": 80,
        "active_hours": {"start": "08:00", "end": "23:00", "tz": "Asia/Colombo"},
        "retention_days_text": None,
    }


def test_five_labels_converted_disabled():
    by_key = {key: (name, managed, enabled) for key, name, managed, enabled in seed.LABELS}
    assert set(by_key) == {
        "HUMAN_NEEDED", "LINK_SENT", "DOWNLOAD_REPORTED", "APP_DOWNLOADED", "CONVERTED",
    }  # fmt: skip
    assert [k for k, (_, _, enabled) in by_key.items() if not enabled] == ["CONVERTED"]
    assert by_key["HUMAN_NEEDED"][1] is True


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("Real  Person", "real person"),
        ("විත්ඩ්‍රෝ", "විත්ඩ්රෝ"),
        ("​කෙනෙක්﻿", "කෙනෙක්"),
        ("é", "é"),  # NFC
    ],
)  # fmt: skip
def test_seed_normalize(raw, normalized):
    assert seed.seed_normalize(raw) == normalized


def test_every_topic_has_terms_in_every_language():
    rows = seed.sensitive_rows()
    assert {r["topic"] for r in rows} == TOPICS
    for topic in TOPICS:
        languages = {r["language"] for r in rows if r["topic"] == topic}
        # Each topic covers Sinhala script, and English through "en" or language-free terms.
        assert "si" in languages, topic
        assert languages & {"en", None}, topic


def test_terms_are_normalized_and_unique():
    rows = seed.sensitive_rows()
    punctuation = set(string.punctuation) | {"෴"}  # Sinhala kunddaliya
    for r in rows:
        term = r["normalized_term"]
        assert term == unicodedata.normalize("NFC", term)
        assert term == term.casefold()
        assert term == " ".join(term.split()) and term
        assert not set(term) & ({"​", "‌", "‍", "﻿"} | punctuation), term
        assert r["language"] in {None, "si", "si-Latn", "en"}
    keys = [(r["normalized_term"], r["topic"]) for r in rows]
    assert len(keys) == len(set(keys))
    terms = [r["normalized_term"] for r in rows]
    assert len(terms) == len(set(terms)), "a term should map to one topic"
