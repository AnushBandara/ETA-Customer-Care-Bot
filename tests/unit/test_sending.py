"""Sending helpers that need no database (plan S9). The flow is in
tests/integration/test_sending.py.
"""

import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.jobs.celery_app import app as celery
from app.jobs.claims import ClaimLost
from app.jobs.tasks import HANDLERS
from app.meta import errors
from app.meta import graph as meta_graph
from app.sending import dispatch, profile, reconcile
from app.sending.authorize import Dispatch

READY = Dispatch(7, "page-1", "p1", "Hi", [], "ob:7")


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
    monkeypatch.setattr(meta_graph, "graph", lambda page_id: FakeGraph(result))
    outcome, got = dispatch.send(READY)
    assert (outcome.kind, got) == (kind, mid)


class SlowGraph:
    def get_first_name(self, psid):
        time.sleep(1)
        return httpx.Response(200, json={"first_name": "Late"})


class BrokenGraph:
    def get_first_name(self, psid):
        raise RuntimeError("unexpected")


def test_lookup_has_one_overall_time_limit(monkeypatch):
    monkeypatch.setattr(meta_graph, "graph", lambda page_id: SlowGraph())
    monkeypatch.setattr(meta_graph, "PROFILE_TIMEOUT", 0.1)
    start = time.monotonic()
    result = profile.lookup("page-1", "p1")
    assert time.monotonic() - start < 0.5
    assert errors.classify(result).kind == errors.UNCERTAIN


def test_lookup_turns_any_failure_into_no_name(monkeypatch):
    monkeypatch.setattr(meta_graph, "graph", lambda page_id: BrokenGraph())
    assert errors.classify(profile.lookup("page-1", "p1")).kind == errors.UNCERTAIN


class LostClaimJob:
    id, attempts, queue = 1, 1, "send"


def test_finish_job_survives_a_lost_claim(monkeypatch, caplog):
    def lost(*args, **kwargs):
        raise ClaimLost(1)

    @contextmanager
    def tx():
        yield None

    monkeypatch.setattr(dispatch, "transaction", tx)
    monkeypatch.setattr(dispatch, "complete", lost)
    monkeypatch.setattr(dispatch, "retry_later", lost)
    dispatch.finish_job(LostClaimJob(), dispatch.DONE)
    dispatch.finish_job(LostClaimJob(), dispatch.Next("retry", 2.0, "temporary"))
    assert caplog.text.count("claim lost") == 2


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


def test_a_page_token_that_cannot_be_read_is_a_definite_auth_failure(monkeypatch):
    # Nothing left the process, so the reply is not left 'possibly sent' (REL-01, §26.2).
    from app.meta.tokens import TokenKeyError

    def unreadable(page_id):
        raise TokenKeyError("the Page token cannot be read with this PAGE_TOKEN_KEY")

    monkeypatch.setattr(meta_graph, "graph", unreadable)
    outcome, mid = dispatch.send(READY)
    assert (outcome.kind, outcome.reason, mid) == (errors.AUTH, "token_key", None)


def test_a_token_that_cannot_be_loaded_is_retried(monkeypatch):
    def database_down(page_id):
        raise ConnectionError("down")

    monkeypatch.setattr(meta_graph, "graph", database_down)
    outcome, _ = dispatch.send(READY)
    assert (outcome.kind, outcome.reason) == (errors.RETRYABLE, "graph_setup:ConnectionError")
