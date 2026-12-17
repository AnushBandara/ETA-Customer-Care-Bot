"""Decide handler pieces that need no database (plan S8). The full flow is in
tests/integration/test_decide.py.
"""

from types import SimpleNamespace

import pytest

from app.budget.blockers import pause_reason
from app.db.settings import get_int_setting, get_setting
from app.jobs.celery_app import app as celery
from app.jobs.tasks import HANDLERS
from app.routing import decide
from app.routing.triggers import find_trigger


@pytest.mark.parametrize(
    ("types", "reason"),
    [
        (["image"], "IMAGE"),
        (["image", "image"], "IMAGE"),
        (["audio"], "VOICE"),
        (["image", "audio"], "VOICE"),
        (["video"], "UNSUPPORTED_ATTACHMENT"),
        (["file"], "UNSUPPORTED_ATTACHMENT"),
        (["image", "file"], "UNSUPPORTED_ATTACHMENT"),
        ([], "UNSUPPORTED_ATTACHMENT"),
        (None, "UNSUPPORTED_ATTACHMENT"),
    ],
)
def test_attachment_reason(types, reason):
    event = SimpleNamespace(kind="attachment", attachment_types=types)
    assert decide.attachment_reason(None, None, event) == reason


def test_handler_is_registered_for_every_worker():
    assert HANDLERS["decide"] is decide.handle_decide
    assert "app.routing.decide" in celery.conf.include


PAGE = SimpleNamespace(
    id="p1", languages=["si", "si-Latn", "en"], model_languages=[], default_language=None
)


def turn(kind, text, language=None, reason=None, page=PAGE, ai=None, ai_status=None):
    conv = SimpleNamespace(language=language, language_reason=reason)
    event = SimpleNamespace(kind=kind, text=text, ai_language=ai, ai_language_status=ai_status)
    return decide.Turn(None, conv, event, page), conv


def test_the_ai_detectors_language_is_used_and_remembered():
    t, conv = turn("text", "qwrt zxcv", ai="si-Latn", ai_status="ok")
    assert (t.resolution.language, t.resolution.reason) == ("si-Latn", "ai")
    assert (conv.language, conv.language_reason) == ("si-Latn", "detected")
    sure, _ = turn("text", "oya kohomada", ai="en", ai_status="ok")  # the AI wins when asked
    assert (sure.resolution.language, sure.resolution.reason) == ("en", "ai")


@pytest.mark.parametrize(
    ("kind", "language", "reason", "ai", "ai_status"),
    [
        ("text", "en", "menu", "si-Latn", "ok"),  # a menu choice wins (LANG-03)
        ("text", None, None, "ta", "ok"),  # not a language of this Page
        ("text", None, None, None, "unknown"),
        ("text", None, None, None, "timeout"),
        ("quick_reply", None, None, "si-Latn", "ok"),  # never for a tapped label
    ],
)  # fmt: skip
def test_the_ai_detectors_language_is_not_used(kind, language, reason, ai, ai_status):
    t, _ = turn(kind, "qwrt zxcv", language, reason, ai=ai, ai_status=ai_status)
    assert t.resolution.reason != "ai"


def test_clear_text_is_remembered():
    t, conv = turn("text", "oya kohomada", "en", "detected")
    assert (t.resolution.language, t.resolution.reason) == ("si-Latn", "detected")
    assert (conv.language, conv.language_reason) == ("si-Latn", "detected")


@pytest.mark.parametrize(
    ("language", "reason", "expected"),
    [("si", "menu", ("si", "menu")), ("si-Latn", "detected", ("si-Latn", "context"))],
)
def test_tapped_label_uses_the_known_language(language, reason, expected):
    t, conv = turn("quick_reply", "Yes please send the link", language, reason)
    assert (t.resolution.language, t.resolution.reason) == expected
    assert t.resolution.remember is False
    assert conv.language == language


def test_tapped_label_without_a_known_language_is_used_once():
    t, conv = turn("postback", "Get Started")
    assert (t.resolution.language, t.resolution.reason) == ("en", "button")
    assert t.resolution.remember is False
    assert conv.language is None


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("NO_CAP", "BUDGET_PAUSED"),
        ("BUDGET", "BUDGET_PAUSED"),
        ("LEDGER_DRIFT", "BUDGET_PAUSED"),
        ("MANUAL_PAUSE", "MANUAL_PAUSE"),
        ("META_AUTH", "MANUAL_PAUSE"),
        ("RESTORED", "MANUAL_PAUSE"),
    ],
)
def test_blocker_reasons(kind, reason):
    assert pause_reason(kind) == reason


class FakeSession:
    def __init__(self, value):
        self.value = value

    def scalar(self, statement):
        return self.value


@pytest.mark.parametrize(("stored", "expected"), [(None, "default"), (0, 0), ("x", "x")])
def test_get_setting(stored, expected):
    assert get_setting(FakeSession(stored), "k", "default") == expected


@pytest.mark.parametrize(
    ("stored", "expected"),
    [(None, 300), (30, 30), ("45", 45), ("5 minutes", 300), ({"a": 1}, 300), (-1, 0)],
)
def test_get_int_setting(stored, expected):
    assert get_int_setting(FakeSession(stored), "k", 300) == expected


def test_empty_text_triggers_nothing_without_a_query():
    assert find_trigger(None, "p1", "", "en", SimpleNamespace(), None) is None
