"""Handoff and label logic without a database: a fake session records the SQL (plan S4.4).

The real behaviour is tested in tests/integration/test_handoff.py.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.db.models.handoffs import Handoff
from app.handoff import handoff, labels


class FakeSession:
    def __init__(self, *scalars, open_handoff=None):
        self.results = list(scalars)
        self.open_handoff = open_handoff
        self.sql = []
        self.added = []
        self.info = {}

    def _record(self, statement):
        self.sql.append(str(statement.compile(dialect=postgresql.dialect())))

    def scalar(self, statement):
        self._record(statement)
        return self.results.pop(0)

    def scalars(self, statement):
        self._record(statement)
        return SimpleNamespace(one_or_none=lambda: self.open_handoff)

    def execute(self, statement):
        self._record(statement)
        return SimpleNamespace(rowcount=0)

    def add(self, row):
        self.added.append(row)

    def get(self, _model, _id):
        return SimpleNamespace(id=_id, page_id="123", psid="u1")  # a Messenger Page

    def flush(self):
        for row in self.added:
            if isinstance(row, Handoff):
                row.id = 77


@pytest.fixture
def calls(monkeypatch):
    recorded = []
    monkeypatch.setattr(handoff, "set_label", lambda *args: recorded.append(("label", *args)))
    monkeypatch.setattr(handoff, "cancel_jobs", lambda *args: recorded.append(("cancel", *args)))
    monkeypatch.setattr(handoff, "holds_conversation_lock", lambda *args: True)
    monkeypatch.setattr(
        handoff, "conversation_lock", lambda *args, **kw: recorded.append(("lock", *args, kw))
    )
    return recorded


def audits(session):
    return [(a.actor_id, a.action, a.target_id, a.details) for a in session.added[1:]]


# --- set_label ---------------------------------------------------------------------------


def test_set_label_does_nothing_for_unusable_label():
    session = FakeSession(None)
    assert labels.set_label(session, 1, "HUMAN_NEEDED", True) is None
    [check] = session.sql
    # Only an enabled label mapped on the conversation's Page (LBL-01, design §26.1).
    assert "enabled" in check and "JOIN page_labels" in check and "conversations.id" in check


def test_add_upserts_only_when_not_already_wanted():
    session = FakeSession("HUMAN_NEEDED", None)
    assert labels.set_label(session, 1, "HUMAN_NEEDED", True) is None
    upsert = session.sql[1]
    assert "ON CONFLICT (conversation_id, label_key) DO UPDATE" in upsert
    assert "desired_seq = (contact_labels.desired_seq +" in upsert
    assert "WHERE NOT contact_labels.desired" in upsert


def test_remove_updates_only_a_wanted_label():
    session = FakeSession("HUMAN_NEEDED", None)
    assert labels.set_label(session, 1, "HUMAN_NEEDED", False) is None
    remove = session.sql[1]
    assert remove.startswith("UPDATE contact_labels SET desired=")
    assert "INSERT" not in remove and "AND contact_labels.desired RETURNING" in remove


@pytest.mark.parametrize("desired", [True, False])
def test_set_label_queues_sync_job(monkeypatch, desired):
    created, published = [], []
    monkeypatch.setattr(labels, "create_job", lambda *args: created.append(args) or 9)
    monkeypatch.setattr(labels, "publish_after_commit", lambda *args: published.append(args))
    session = FakeSession("HUMAN_NEEDED", 4)

    assert labels.set_label(session, 1, "HUMAN_NEEDED", desired) == 9
    assert created == [(session, "label_sync", "labels", "label:1:HUMAN_NEEDED:4", 1)]
    assert published == [(session, 9, "labels")]


def test_set_label_skips_publish_if_job_exists(monkeypatch):
    published = []
    monkeypatch.setattr(labels, "create_job", lambda *args: None)
    monkeypatch.setattr(labels, "publish_after_commit", lambda *args: published.append(args))
    assert labels.set_label(FakeSession("HUMAN_NEEDED", 1), 1, "HUMAN_NEEDED", True) is None
    assert published == []


# --- open_handoff ------------------------------------------------------------------------


def conversation():
    return SimpleNamespace(id=5, page_id="123", ownership="bot", pending_attachment=True)


def test_open_handoff_needs_the_lock(calls, monkeypatch):
    monkeypatch.setattr(handoff, "holds_conversation_lock", lambda *args: False)
    conv = conversation()
    with pytest.raises(RuntimeError, match="conversation lock"):
        handoff.open_handoff(FakeSession(), conv, "NO_MATCH")
    assert conv.ownership == "bot" and calls == []


def test_open_handoff_creates_handoff(calls):
    conv = conversation()
    session = FakeSession()

    assert handoff.open_handoff(session, conv, "NO_MATCH") == 77
    assert conv.ownership == "human"
    assert conv.pending_attachment is True
    decisions, outbound, find = session.sql
    assert "UPDATE decisions SET status" in decisions
    assert "UPDATE outbound_messages SET status" in outbound
    assert "FROM handoffs" in find and "handoffs.status =" in find
    new = session.added[0]
    assert (new.conversation_id, new.status, new.primary_reason, new.reasons) == (
        5,
        "open",
        "NO_MATCH",
        ["NO_MATCH"],
    )
    assert calls == [
        ("cancel", session, 5, ("decide", "send")),
        ("label", session, 5, "HUMAN_NEEDED", True),
    ]
    assert audits(session) == [(None, "handoff_open", "77", {"reason": "NO_MATCH"})]


def test_open_handoff_adds_a_new_reason_once(calls):
    existing = Handoff(id=40, primary_reason="NO_MATCH", reasons=["NO_MATCH"])
    session = FakeSession(open_handoff=existing)
    session.added.append(None)  # audits() skips the first row

    assert handoff.open_handoff(session, conversation(), "IMAGE") == 40
    assert handoff.open_handoff(session, conversation(), "IMAGE") == 40
    assert (existing.primary_reason, existing.reasons) == ("NO_MATCH", ["NO_MATCH", "IMAGE"])
    assert audits(session) == [(None, "handoff_reason", "40", {"reason": "IMAGE"})]
    assert [c[0] for c in calls].count("label") == 2  # set_label skips unchanged labels


@pytest.mark.parametrize("reason", sorted(handoff.ATTACHMENT_REASONS))
def test_attachment_reasons_clear_pending_attachment(calls, reason):
    conv = conversation()
    handoff.open_handoff(FakeSession(), conv, reason)
    assert conv.pending_attachment is False


# --- resolve_handoff ---------------------------------------------------------------------


def test_resolve_unknown_handoff_does_nothing(calls):
    session = FakeSession(None)
    assert handoff.resolve_handoff(session, 3, 8, return_to_bot=True) is False
    assert len(session.sql) == 1 and calls == [] and session.added == []


def test_resolve_not_open_does_nothing(calls):
    session = FakeSession(5, None)
    assert handoff.resolve_handoff(session, 3, 8, return_to_bot=True) is False
    assert calls == [("lock", session, 5, {"wait": True})]
    assert session.added == []


@pytest.mark.parametrize(
    ("return_to_bot", "resolution", "statements"),
    [(False, "resolved_paused", 2), (True, "returned_to_bot", 3)],
)
def test_resolve(calls, return_to_bot, resolution, statements):
    session = FakeSession(5, 3)
    assert handoff.resolve_handoff(session, 3, 8, return_to_bot) is True
    assert len(session.sql) == statements
    if return_to_bot:
        back = session.sql[2]
        assert "ownership" in back and "bot_resume_after=now()" in back
        assert "pending_attachment" in back
    assert calls == [
        ("lock", session, 5, {"wait": True}),
        ("label", session, 5, "HUMAN_NEEDED", False),
    ]
    [audit] = session.added
    assert (audit.actor_id, audit.action, audit.details) == (
        8,
        "handoff_resolve",
        {"resolution": resolution},
    )
