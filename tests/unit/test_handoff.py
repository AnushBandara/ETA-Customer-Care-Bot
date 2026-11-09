"""Handoff and label logic without a database: a fake session records the SQL (plan S4.4).

The real behaviour is tested in tests/integration/test_handoff.py.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.handoff import handoff, labels


class FakeSession:
    def __init__(self, *scalars):
        self.scalars = list(scalars)
        self.sql = []
        self.added = []
        self.info = {}

    def _record(self, statement):
        self.sql.append(str(statement.compile(dialect=postgresql.dialect())))

    def scalar(self, statement):
        self._record(statement)
        return self.scalars.pop(0)

    def execute(self, statement):
        self._record(statement)
        return SimpleNamespace(rowcount=0)

    def add(self, row):
        self.added.append(row)


@pytest.fixture
def calls(monkeypatch):
    recorded = []
    monkeypatch.setattr(handoff, "set_label", lambda *args: recorded.append(("label", *args)))
    monkeypatch.setattr(handoff, "cancel_jobs", lambda *args: recorded.append(("cancel", *args)))
    return recorded


# --- set_label ---------------------------------------------------------------------------


def test_set_label_does_nothing_for_unusable_label():
    session = FakeSession(None)
    assert labels.set_label(session, 1, "HUMAN_NEEDED", True) is None
    [check] = session.sql
    assert "enabled" in check and "graph_label_id IS NOT NULL" in check


def test_set_label_upsert_changes_only_a_different_value():
    session = FakeSession("HUMAN_NEEDED", None)
    assert labels.set_label(session, 1, "HUMAN_NEEDED", True) is None
    upsert = session.sql[1]
    assert "ON CONFLICT (conversation_id, label_key) DO UPDATE" in upsert
    assert "desired_seq = (contact_labels.desired_seq +" in upsert
    assert "WHERE contact_labels.desired != excluded.desired" in upsert


def test_set_label_queues_sync_job(monkeypatch):
    created, published = [], []
    monkeypatch.setattr(labels, "create_job", lambda *args: created.append(args) or 9)
    monkeypatch.setattr(labels, "publish_after_commit", lambda *args: published.append(args))
    session = FakeSession("HUMAN_NEEDED", 4)

    assert labels.set_label(session, 1, "HUMAN_NEEDED", False) == 9
    assert created == [(session, "label_sync", "labels", "label:1:HUMAN_NEEDED:4", 1)]
    assert published == [(session, 9, "labels")]


def test_set_label_skips_publish_if_job_exists(monkeypatch):
    published = []
    monkeypatch.setattr(labels, "create_job", lambda *args: None)
    monkeypatch.setattr(labels, "publish_after_commit", lambda *args: published.append(args))
    assert labels.set_label(FakeSession("HUMAN_NEEDED", 1), 1, "HUMAN_NEEDED", True) is None
    assert published == []


# --- open_handoff ------------------------------------------------------------------------


def conversation(**kwargs):
    return SimpleNamespace(id=5, ownership="bot", pending_attachment=True, **kwargs)


def test_open_handoff_steps(calls):
    conv = conversation()
    session = FakeSession(77)

    assert handoff.open_handoff(session, conv, "NO_MATCH") == 77
    assert conv.ownership == "human"
    assert conv.pending_attachment is True
    decisions, outbound, upsert = session.sql
    assert "UPDATE decisions SET status" in decisions
    assert "UPDATE outbound_messages SET status" in outbound
    assert "ON CONFLICT (conversation_id) WHERE status =" in upsert
    assert "array_append(handoffs.reasons" in upsert
    assert calls == [
        ("cancel", session, 5, ("decide", "send")),
        ("label", session, 5, "HUMAN_NEEDED", True),
    ]
    [audit] = session.added
    assert (audit.actor_id, audit.action, audit.target_type, audit.target_id, audit.details) == (
        None,
        "handoff_open",
        "handoff",
        "77",
        {"reason": "NO_MATCH"},
    )


@pytest.mark.parametrize("reason", sorted(handoff.ATTACHMENT_REASONS))
def test_attachment_reasons_clear_pending_attachment(calls, reason):
    conv = conversation()
    handoff.open_handoff(FakeSession(1), conv, reason)
    assert conv.pending_attachment is False


# --- resolve_handoff ---------------------------------------------------------------------


def test_resolve_not_open_does_nothing(calls):
    session = FakeSession(None)
    assert handoff.resolve_handoff(session, 3, 8, return_to_bot=True) is False
    assert len(session.sql) == 1 and calls == [] and session.added == []


@pytest.mark.parametrize(
    ("return_to_bot", "resolution", "statements"),
    [(False, "resolved_paused", 1), (True, "returned_to_bot", 2)],
)
def test_resolve(calls, return_to_bot, resolution, statements):
    session = FakeSession(5)
    assert handoff.resolve_handoff(session, 3, 8, return_to_bot) is True
    assert len(session.sql) == statements
    if return_to_bot:
        assert "ownership" in session.sql[1] and "bot_resume_after=now()" in session.sql[1]
    assert calls == [("label", session, 5, "HUMAN_NEEDED", False)]
    [audit] = session.added
    assert (audit.actor_id, audit.action, audit.details) == (
        8,
        "handoff_resolve",
        {"resolution": resolution},
    )
