"""Sending helpers that need no database (plan S9). The flow is in
tests/integration/test_sending.py.
"""

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.jobs.celery_app import app as celery
from app.jobs.tasks import HANDLERS
from app.meta import errors
from app.meta import graph as meta_graph
from app.sending import dispatch, profile, reconcile
from app.sending.authorize import Dispatch

READY = Dispatch(7, "p1", "Hi", [], "ob:7")


class FakeGraph:
    def __init__(self, result):
        self.result = result

    def send_message(self, *args):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.mark.parametrize(
    ("result", "kind", "mid"),
    [
        (httpx.Response(200, json={"message_id": "m1"}), errors.OK, "m1"),
        (httpx.Response(200, json={}), errors.UNCERTAIN, None),
        (httpx.Response(200, text="not json"), errors.UNCERTAIN, None),
        (httpx.Response(200, json=[]), errors.UNCERTAIN, None),
        (httpx.Response(400, json={"error": {"code": 4}}), errors.RETRYABLE, None),
        (httpx.ReadTimeout("slow"), errors.UNCERTAIN, None),
        (httpx.ConnectError("refused"), errors.RETRYABLE, None),
    ],
)
def test_send(monkeypatch, result, kind, mid):
    monkeypatch.setattr(meta_graph, "graph", lambda: FakeGraph(result))
    outcome, got = dispatch.send(READY)
    assert (outcome.kind, got) == (kind, mid)


@pytest.mark.parametrize(
    ("last_error", "tries"),
    [(None, 0), ("connect", 0), ("rate_limit:3", 3), ("rate_limit:x", 0), ("rate_limit:", 0)],
)
def test_rate_limit_tries(last_error, tries):
    assert dispatch._rate_limit_tries(last_error) == tries


def test_detail_has_codes_only():
    outcome = errors.Outcome(errors.PERMANENT, "http_400", 100, None)
    assert dispatch._detail(outcome) == "http_400 code=100 subcode=None"


def test_metadata():
    assert reconcile.metadata(42) == "ob:42"


def test_reconcile_echo_ignores_foreign_metadata():
    # Neither form reaches the database.
    reconcile.reconcile_echo(None, None, "other:1", "m")
    reconcile.reconcile_echo(None, None, "ob:not-a-number", "m")


@pytest.mark.parametrize(
    ("age", "due"), [(None, True), (timedelta(days=29), False), (timedelta(days=30), True)]
)
def test_due_for_lookup(age, due):
    now = datetime(2026, 11, 9, tzinfo=UTC)
    assert profile.due_for_lookup(None if age is None else now - age, now) is due


def test_handlers_and_tasks_are_registered_for_every_worker():
    assert HANDLERS["send"] is dispatch.handle_send
    assert HANDLERS["profile_fetch"] is profile.handle_profile_fetch
    for module in ("app.sending.dispatch", "app.sending.profile", "app.sending.reconcile"):
        assert module in celery.conf.include
    assert "app.sending.reconcile.resolve_dispatching_sends" in celery.tasks
    assert "app.sending.profile.refresh_profiles" in celery.tasks
