"""Handoff and label state against the real database (design §13.1 to §13.3, plan S4.4)."""

import threading

import pytest
from sqlalchemy import text

from app.db.models.conversations import Conversation
from app.db.session import get_engine, transaction
from app.handoff.handoff import open_handoff, resolve_handoff, return_paused
from app.handoff.labels import set_label
from app.jobs import tasks
from app.jobs.claims import create_job
from app.jobs.locks import conversation_lock

PAGE = "p-handoff"


def sql(statement: str, **params):
    with get_engine().begin() as conn:
        return conn.execute(text(statement), params)


@pytest.fixture(autouse=True)
def clean():
    saved = sql("SELECT key, enabled FROM label_definitions").all()
    sql("INSERT INTO pages (id, name) VALUES (:p, 'Handoff') ON CONFLICT DO NOTHING", p=PAGE)
    yield
    sql(
        "DELETE FROM audit_log WHERE target_type = 'handoff' AND target_id IN "
        "(SELECT h.id::text FROM handoffs h JOIN conversations c ON c.id = h.conversation_id "
        "WHERE c.page_id = :p)",
        p=PAGE,
    )
    sql(
        "DELETE FROM audit_log WHERE action = 'conversation_return' AND target_id IN "
        "(SELECT id::text FROM conversations WHERE page_id = :p)",
        p=PAGE,
    )
    for table in ("jobs", "contact_labels", "handoffs", "outbound_messages", "decisions", "events"):
        # Fixed table names, no input.
        sql(
            f"DELETE FROM {table} WHERE conversation_id IN "  # noqa: S608
            "(SELECT id FROM conversations WHERE page_id = :p)",
            p=PAGE,
        )
    sql("DELETE FROM conversations WHERE page_id = :p", p=PAGE)
    sql("DELETE FROM messages WHERE key LIKE 'HO-%'")
    sql("DELETE FROM users WHERE email = 'staff@handoff.test'")
    sql("DELETE FROM page_labels WHERE page_id = :p", p=PAGE)
    sql("DELETE FROM pages WHERE id = :p", p=PAGE)
    for key, enabled in saved:
        sql("UPDATE label_definitions SET enabled = :e WHERE key = :k", k=key, e=enabled)


@pytest.fixture(autouse=True)
def published(monkeypatch):
    calls = []
    monkeypatch.setattr(tasks, "publish", lambda *args: calls.append(args) or True)
    return calls


@pytest.fixture
def mapped():
    sql(
        "INSERT INTO page_labels (page_id, label_key, graph_label_id) "
        "SELECT :p, key, 'g-' || key FROM label_definitions",
        p=PAGE,
    )


@pytest.fixture
def conv() -> int:
    return sql(
        "INSERT INTO conversations (page_id, psid, pending_attachment) "
        "VALUES (:p, 'u1', true) RETURNING id",
        p=PAGE,
    ).scalar()


@pytest.fixture
def staff() -> int:
    return sql(
        "INSERT INTO users (email, name, role, password_hash) "
        "VALUES ('staff@handoff.test', 'S', 'rep', 'x') RETURNING id"
    ).scalar()


def open_(conv_id: int, reason: str) -> int:
    with transaction() as session:
        assert conversation_lock(session, conv_id)
        return open_handoff(session, session.get(Conversation, conv_id), reason)


def resolve(handoff_id: int, user_id: int, return_to_bot: bool) -> bool:
    with transaction() as session:
        return resolve_handoff(session, handoff_id, user_id, return_to_bot)


def conversation(conv_id):
    return sql("SELECT * FROM conversations WHERE id = :c", c=conv_id).one()


def handoffs(conv_id):
    return sql("SELECT * FROM handoffs WHERE conversation_id = :c ORDER BY id", c=conv_id).all()


def label(conv_id, key="HUMAN_NEEDED"):
    return sql(
        "SELECT * FROM contact_labels WHERE conversation_id = :c AND label_key = :k",
        c=conv_id,
        k=key,
    ).one_or_none()


def label_jobs(conv_id):
    return sql(
        "SELECT id, queue, idempotency_key, status FROM jobs "
        "WHERE conversation_id = :c AND kind = 'label_sync' ORDER BY id",
        c=conv_id,
    ).all()


def outbound_count() -> int:
    return sql("SELECT count(*) FROM outbound_messages").scalar()


# --- open_handoff ------------------------------------------------------------------------


def test_open_handoff_pauses_bot_and_queues_label(conv, mapped, published):
    before = outbound_count()
    handoff_id = open_(conv, "NO_MATCH")

    assert conversation(conv).ownership == "human"
    [h] = handoffs(conv)
    assert (h.id, h.status, h.primary_reason, h.reasons) == (
        handoff_id,
        "open",
        "NO_MATCH",
        ["NO_MATCH"],
    )
    row = label(conv)
    assert (row.desired, row.desired_seq, row.sync_status, row.observed) == (
        True,
        1,
        "pending",
        None,
    )
    [job] = label_jobs(conv)
    assert (job.queue, job.idempotency_key, job.status) == (
        "labels",
        f"label:{conv}:HUMAN_NEEDED:1",
        "pending",
    )
    assert published == [(job.id, "labels", 0)]
    audit = sql(
        "SELECT actor_id, action, details FROM audit_log "
        "WHERE target_type = 'handoff' AND target_id = :h",
        h=str(handoff_id),
    ).one()
    assert tuple(audit) == (None, "handoff_open", {"reason": "NO_MATCH"})
    assert outbound_count() == before  # silent: nothing is sent (HND-01)


def test_duplicate_open_calls_merge_reasons_into_one_handoff(conv, mapped):
    first = open_(conv, "NO_MATCH")
    assert open_(conv, "IMAGE") == first
    assert open_(conv, "NO_MATCH") == first

    [h] = handoffs(conv)
    assert (h.primary_reason, h.reasons) == ("NO_MATCH", ["NO_MATCH", "IMAGE"])
    assert len(label_jobs(conv)) == 1  # the label was already wanted
    assert label(conv).desired_seq == 1
    audit = sql(
        "SELECT action, details FROM audit_log WHERE target_type = 'handoff' "
        "AND target_id = :h ORDER BY id",
        h=str(first),
    ).all()
    assert [tuple(a) for a in audit] == [
        ("handoff_open", {"reason": "NO_MATCH"}),
        ("handoff_reason", {"reason": "IMAGE"}),
    ]


def test_open_handoff_needs_the_conversation_lock(conv):
    with pytest.raises(RuntimeError, match="conversation lock"), transaction() as session:
        open_handoff(session, session.get(Conversation, conv), "NO_MATCH")
    assert handoffs(conv) == []


def test_label_mapped_after_opening_is_set_on_the_next_open(conv):
    open_(conv, "NO_MATCH")
    assert label(conv) is None
    sql(
        "INSERT INTO page_labels (page_id, label_key, graph_label_id) "
        "VALUES (:p, 'HUMAN_NEEDED', 'g-1')",
        p=PAGE,
    )
    open_(conv, "IMAGE")
    assert (label(conv).desired, label(conv).desired_seq) == (True, 1)


def test_open_handoff_cancels_unsent_work(conv):
    message = sql(
        "INSERT INTO messages (page_id, key, name) VALUES (:p, 'HO-1', 'm') RETURNING id", p=PAGE
    ).scalar()
    decisions, outbound = {}, {}
    for n, (d_status, o_status) in enumerate(
        [
            ("awaiting_model", None),
            ("selected", "queued"),
            ("selected", "authorized"),
            ("sent", "dispatching"),
            ("sent", "sent"),
        ]
    ):
        event = sql(
            "INSERT INTO events (page_id, source_key, conversation_id, kind, direction, meta_ts) "
            "VALUES (:p, :k, :c, 'text', 'in', now()) RETURNING id",
            p=PAGE,
            k=f"e{n}",
            c=conv,
        ).scalar()
        decision = sql(
            "INSERT INTO decisions (conversation_id, trigger_event_id, revision, path, status) "
            "VALUES (:c, :e, 1, 'rule', :s) RETURNING id",
            c=conv,
            e=event,
            s=d_status,
        ).scalar()
        decisions[decision] = d_status
        if o_status:
            outbound[
                sql(
                    "INSERT INTO outbound_messages "
                    "(decision_id, conversation_id, message_id, status) "
                    "VALUES (:d, :c, :m, :s) RETURNING id",
                    d=decision,
                    c=conv,
                    m=message,
                    s=o_status,
                ).scalar()
            ] = o_status
    with transaction() as session:
        jobs = {
            name: create_job(session, kind, "inbound", f"ho:{conv}:{name}", conv)
            for name, kind in [
                ("decide", "decide"),
                ("send", "send"),
                ("profile", "profile_fetch"),
                ("claimed_send", "send"),
            ]
        }
    sql("UPDATE jobs SET status = 'claimed' WHERE id = :j", j=jobs["claimed_send"])
    before = outbound_count()

    open_(conv, "STAFF_TAKEOVER")

    cancelled = {"awaiting_model", "selected", "queued", "authorized"}
    for decision, old in decisions.items():
        new = sql("SELECT status FROM decisions WHERE id = :d", d=decision).scalar()
        assert new == ("cancelled" if old in cancelled else old)
    for out, old in outbound.items():
        new = sql("SELECT status FROM outbound_messages WHERE id = :o", o=out).scalar()
        assert new == ("cancelled" if old in cancelled else old)
    status = {
        name: sql("SELECT status FROM jobs WHERE id = :j", j=job).scalar()
        for name, job in jobs.items()
    }
    assert status == {
        "decide": "cancelled",
        "send": "cancelled",
        "profile": "pending",
        "claimed_send": "claimed",  # a running send rechecks its outbound row (design §8)
    }
    assert outbound_count() == before


def test_many_opens_in_one_transaction(conv):
    # More runs than psycopg's prepare threshold (5) on one connection.
    with transaction() as session:
        assert conversation_lock(session, conv)
        c = session.get(Conversation, conv)
        ids = {open_handoff(session, c, reason) for reason in ["NO_MATCH", "IMAGE"] * 10}
    assert len(ids) == 1
    assert handoffs(conv)[0].reasons == ["NO_MATCH", "IMAGE"]


@pytest.mark.parametrize(
    ("reason", "pending_after"),
    [("IMAGE", False), ("VOICE", False), ("UNSUPPORTED_ATTACHMENT", False), ("NO_MATCH", True)],
)
def test_attachment_reason_clears_pending_attachment(conv, reason, pending_after):
    open_(conv, reason)
    assert conversation(conv).pending_attachment is pending_after


def test_unmapped_label_still_opens_handoff(conv, published):
    open_(conv, "NO_MATCH")  # not mapped on the Page yet (setup not run)
    assert len(handoffs(conv)) == 1
    assert conversation(conv).ownership == "human"
    assert label(conv) is None
    assert label_jobs(conv) == []
    assert published == []


def test_disabled_label_is_not_set(conv, mapped):
    sql("UPDATE label_definitions SET enabled = false WHERE key = 'HUMAN_NEEDED'")
    open_(conv, "NO_MATCH")
    assert label(conv) is None
    assert label_jobs(conv) == []


def test_failed_open_rolls_back_everything(conv, mapped, published):
    with pytest.raises(ZeroDivisionError), transaction() as session:
        assert conversation_lock(session, conv)
        open_handoff(session, session.get(Conversation, conv), "NO_MATCH")
        raise ZeroDivisionError
    assert conversation(conv).ownership == "bot"
    assert handoffs(conv) == []
    assert label(conv) is None
    assert published == []


# --- resolve_handoff ---------------------------------------------------------------------


def test_resolve_keeps_bot_paused_and_removes_label(conv, mapped, staff, published):
    handoff_id = open_(conv, "NO_MATCH")
    assert resolve(handoff_id, staff, return_to_bot=False)

    [h] = handoffs(conv)
    assert (h.status, h.resolution, h.resolved_by) == ("resolved", "resolved_paused", staff)
    assert h.resolved_at is not None
    c = conversation(conv)
    assert (c.ownership, c.bot_resume_after) == ("human", None)
    row = label(conv)
    assert (row.desired, row.desired_seq, row.sync_status) == (False, 2, "pending")
    assert [j.idempotency_key for j in label_jobs(conv)] == [
        f"label:{conv}:HUMAN_NEEDED:1",
        f"label:{conv}:HUMAN_NEEDED:2",
    ]
    audit = sql(
        "SELECT actor_id, details FROM audit_log WHERE action = 'handoff_resolve' "
        "AND target_id = :h",
        h=str(handoff_id),
    ).one()
    assert tuple(audit) == (staff, {"resolution": "resolved_paused"})


def test_return_to_bot_resumes_for_new_messages_only(conv, mapped, staff):
    handoff_id = open_(conv, "HUMAN_REQUESTED")
    assert resolve(handoff_id, staff, return_to_bot=True)

    [h] = handoffs(conv)
    assert (h.status, h.resolution) == ("resolved", "returned_to_bot")
    c = conversation(conv)
    assert c.ownership == "bot"
    now = sql("SELECT now()").scalar()
    assert c.bot_resume_after is not None and c.bot_resume_after <= now
    # An attachment sent while staff owned the chat must not hand the next message back.
    assert c.pending_attachment is False
    assert label(conv).desired is False


def test_resolve_waits_for_the_conversation_lock(conv, staff):
    handoff_id = open_(conv, "NO_MATCH")
    done = threading.Event()
    worker = threading.Thread(target=lambda: resolve(handoff_id, staff, True) and done.set())
    with transaction() as session:
        assert conversation_lock(session, conv)  # a decide or send handler holds it
        worker.start()
        assert not done.wait(0.5)
        assert handoffs(conv)[0].status == "open"
    worker.join(5)
    assert done.is_set()
    assert conversation(conv).ownership == "bot"


def test_resolve_twice_or_unknown_does_nothing(conv, mapped, staff):
    handoff_id = open_(conv, "NO_MATCH")
    assert resolve(handoff_id, staff, return_to_bot=False)
    assert not resolve(handoff_id, staff, return_to_bot=True)
    assert not resolve(-1, staff, return_to_bot=True)
    assert conversation(conv).ownership == "human"
    assert label(conv).desired_seq == 2


def test_return_paused_gives_a_resolved_chat_back(conv, mapped, staff):
    handoff_id = open_(conv, "NO_MATCH")
    with transaction() as session:
        assert not return_paused(session, conv, staff)  # a case is open: use its actions
    resolve(handoff_id, staff, return_to_bot=False)
    with transaction() as session:
        assert return_paused(session, conv, staff)
    row = conversation(conv)
    assert (row.ownership, row.pending_attachment) == ("bot", False)
    assert row.bot_resume_after is not None
    with transaction() as session:
        assert not return_paused(session, conv, staff)  # already the bot's
    audit = sql("SELECT actor_id FROM audit_log WHERE action = 'conversation_return' "
                "AND target_id = :c", c=str(conv)).all()  # fmt: skip
    assert [a.actor_id for a in audit] == [staff]


def test_open_after_resolve_starts_a_new_handoff(conv, mapped, staff):
    first = open_(conv, "NO_MATCH")
    resolve(first, staff, return_to_bot=True)
    second = open_(conv, "IMAGE")

    assert second != first
    assert [(h.status, h.reasons) for h in handoffs(conv)] == [
        ("resolved", ["NO_MATCH"]),
        ("open", ["IMAGE"]),
    ]
    assert conversation(conv).ownership == "human"
    assert (label(conv).desired, label(conv).desired_seq) == (True, 3)


# --- set_label ---------------------------------------------------------------------------


def test_set_label_counts_changes_only(conv, mapped):
    with transaction() as session:
        first = set_label(session, conv, "LINK_SENT", True)
        again = set_label(session, conv, "LINK_SENT", True)
        removed = set_label(session, conv, "LINK_SENT", False)
    assert first is not None and again is None and removed is not None
    row = label(conv, "LINK_SENT")
    assert (row.desired, row.desired_seq) == (False, 2)


def test_removing_a_label_never_set_does_nothing(conv, mapped):
    with transaction() as session:
        assert set_label(session, conv, "LINK_SENT", False) is None
    assert label(conv, "LINK_SENT") is None
    assert label_jobs(conv) == []


def test_set_label_ignores_unknown_label(conv, mapped):
    with transaction() as session:
        assert set_label(session, conv, "NOT_A_LABEL", True) is None
    assert label_jobs(conv) == []


def test_set_label_resets_failed_sync_to_pending(conv, mapped):
    with transaction() as session:
        set_label(session, conv, "HUMAN_NEEDED", True)
    sql(
        "UPDATE contact_labels SET sync_status = 'failed_retrying' WHERE conversation_id = :c",
        c=conv,
    )
    with transaction() as session:
        set_label(session, conv, "HUMAN_NEEDED", False)
    assert label(conv).sync_status == "pending"
