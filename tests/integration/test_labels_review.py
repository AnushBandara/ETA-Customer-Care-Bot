"""Label sync, setup tools, review, and return to bot (plan S10.6: T05, T06, T16)."""

import httpx
import pytest

from app.db.session import transaction
from app.handoff.handoff import resolve_handoff
from app.handoff.labels import reconcile_labels
from app.jobs import tasks
from app.meta import graph as meta_graph
from app.review import review
from app.tools import labels as labels_tool
from app.tools import messenger_profile
from tests.support import flow
from tests.support import webhook as wh
from tests.support.flow import conv, open_handoff_reasons, outbound, post, run_jobs, sql

SPECS = {
    "T_LINK": {
        "variants": {"en": {"text": "Here https://get.test/app"}},
        "triggers": [{"phrase": "send the link"}],
        "link_message": True,
    },
    "T_PLAIN": {"variants": {"en": {"text": "Hello"}}, "triggers": [{"phrase": "plain please"}]},
}


@pytest.fixture(autouse=True)
def flow_db(monkeypatch):
    monkeypatch.setattr(tasks, "publish", lambda *args: True)
    saved = sql("SELECT * FROM page_labels WHERE page_id = :p", p=flow.PAGE).mappings().all()
    with flow.cleaned():
        yield
    sql("DELETE FROM page_labels WHERE page_id = :p", p=flow.PAGE)
    for row in saved:
        sql("INSERT INTO page_labels VALUES (:page_id, :label_key, :graph_label_id)", **row)
    sql("UPDATE settings SET value = '\"all\"' WHERE key = 'review_mode'")
    sql("UPDATE settings SET value = '20' WHERE key = 'review_sample_percent'")


@pytest.fixture
def meta(fake_meta, monkeypatch):
    client = meta_graph.Graph(fake_meta.url, "v23.0", "test-page-token", flow.PAGE)
    monkeypatch.setattr(meta_graph, "graph", lambda page_id: client)
    return fake_meta


@pytest.fixture
def catalog():
    return flow.make_catalog(SPECS)


@pytest.fixture
def mapped(meta):
    """Run the setup tool against the fake Page."""
    assert labels_tool.sync(flow.PAGE)["mapped"] == 4
    return label_ids()


def label_ids() -> dict:
    """The test Page's label Graph IDs (LBL-01: each Page has its own)."""
    return dict(
        sql(
            "SELECT label_key, graph_label_id FROM page_labels WHERE page_id = :p", p=flow.PAGE
        ).all()
    )


def say(body, psid="u1", **kwargs):
    post(wh.text(psid, body, **kwargs))
    run_jobs("decide", "send")


def label(key="HUMAN_NEEDED", psid="u1"):
    return sql(
        "SELECT cl.* FROM contact_labels cl JOIN conversations c ON c.id = cl.conversation_id "
        "WHERE c.page_id = :p AND c.psid = :u AND cl.label_key = :k",
        p=flow.PAGE,
        u=psid,
        k=key,
    ).one_or_none()


def assigned(meta, graph_id, psid="u1"):
    return [graph_id, psid] in meta.state()["assigned"]


def label_jobs():
    return sql("SELECT id FROM jobs WHERE kind = 'label_sync' ORDER BY id").scalars().all()


def handoff_id(psid="u1"):
    return sql(
        "SELECT h.id FROM handoffs h JOIN conversations c ON c.id = h.conversation_id "
        "WHERE c.page_id = :p AND c.psid = :u AND h.status = 'open'",
        p=flow.PAGE,
        u=psid,
    ).scalar()


def staff(catalog) -> int:
    return catalog["user"]


def resolve(catalog, return_to_bot=False):
    with transaction() as session:
        assert resolve_handoff(session, handoff_id(), staff(catalog), return_to_bot)


def review_items():
    return sql("SELECT * FROM review_items ORDER BY id").all()


# --- setup tools -----------------------------------------------------------------------------


def test_label_sync_tool_creates_missing_and_maps_existing(meta):
    meta.configure(labels=["Human Needed", "VIP"])  # one approved label already exists
    existing = {name: i for i, name in meta.state()["labels"].items()}
    expected = {"mapped": 4, "created": 3, "backfilled": 0, "requeued": 0}
    assert labels_tool.sync(flow.PAGE) == expected
    ids = label_ids()
    assert ids["HUMAN_NEEDED"] == existing["Human Needed"]
    assert "CONVERTED" not in ids  # disabled: never created
    names = set(meta.state()["labels"].values())
    assert {"Link Sent", "Download Reported", "App Downloaded"} <= names
    assert "Converted" not in names
    assert labels_tool.sync(flow.PAGE)["created"] == 0  # running it again creates nothing


def test_label_sync_tool_backfills_open_handoffs(meta, catalog):
    say("nothing matches this")  # handed off before the labels were mapped
    assert label() is None
    assert labels_tool.sync(flow.PAGE)["backfilled"] == 1
    assert (label().desired, label().sync_status) == (True, "pending")


def test_label_sync_tool_reports_failure(meta, capsys):
    meta.script({"path": "/custom_labels", "code": 200})
    assert labels_tool.main(["sync", "--page", flow.PAGE]) == 1
    assert "label sync failed" in capsys.readouterr().err
    assert labels_tool.main(["sync", "--page", flow.PAGE]) == 0
    assert "4 mapped" in capsys.readouterr().out


def test_messenger_profile_push(meta, capsys):
    sql(
        "UPDATE pages SET menu_human_label = 'Staff', ice_breakers = CAST(:i AS jsonb) "
        "WHERE id = :p",
        i='[{"question": "How do I start?", "payload": "GET_STARTED"}]',
        p=flow.PAGE,
    )
    assert messenger_profile.main(["push", "--page", flow.PAGE]) == 0
    assert "1 ice breakers" in capsys.readouterr().out
    profile = meta.state()["messenger_profile"]
    assert profile["get_started"] == {"payload": "GET_STARTED"}
    menu = profile["persistent_menu"][0]["call_to_actions"]
    assert [(m["title"], m["payload"]) for m in menu] == [
        ("Staff", "MENU:HUMAN"),
        ("සිංහල", "MENU:LANG:si"),
        ("Singlish", "MENU:LANG:si-Latn"),
        ("English", "MENU:LANG:en"),
    ]
    assert profile["ice_breakers"][0]["call_to_actions"][0]["payload"] == "GET_STARTED"


def test_messenger_profile_push_failure(meta, capsys):
    meta.script({"path": "/messenger_profile", "code": 100})
    assert messenger_profile.main(["push", "--page", flow.PAGE]) == 1
    sql("UPDATE pages SET ice_breakers = '\"bad\"' WHERE id = :p", p=flow.PAGE)
    assert messenger_profile.main(["push", "--page", flow.PAGE]) == 1
    assert capsys.readouterr().err.count("push failed") == 2


# --- T05: handoff, label failure, return to bot ---------------------------------------------


def test_handoff_sends_nothing_and_sets_the_label(meta, mapped, catalog):
    say("nothing matches this")
    assert meta.calls("/me/messages") == []  # silent (HND-01)
    run_jobs("label_sync")
    assert assigned(meta, mapped["HUMAN_NEEDED"])
    row = label()
    assert (row.desired, row.observed, row.observed_seq, row.sync_status) == (
        True,
        True,
        1,
        "synced",
    )


def test_label_failure_keeps_the_handoff(meta, mapped, catalog):
    say("nothing matches this")
    meta.script({"path": "/label", "code": 200})
    run_jobs("label_sync")
    row = label()
    assert (row.sync_status, row.last_error) == ("failed_permission", "permission code=200")
    assert conv().ownership == "human"
    assert open_handoff_reasons() == ["NO_MATCH"]


def test_transient_label_error_retries(meta, mapped, catalog):
    say("nothing matches this")
    meta.script({"path": "/label", "status": 500})
    run_jobs("label_sync", now=False)
    row = label()
    assert (row.sync_status, row.attempts, row.last_error) == ("failed_retrying", 1, "http_500")
    job = sql("SELECT status, attempts FROM jobs WHERE kind = 'label_sync'").one()
    assert tuple(job) == ("pending", 0)  # waiting uses no job attempt
    run_jobs("label_sync")
    assert (label().sync_status, label().attempts) == ("synced", 0)


def test_return_to_bot_skips_the_backlog(meta, mapped, catalog):
    say("nothing matches this")
    say("plain please")  # backlog while staff own it: no decision
    resolve(catalog, return_to_bot=True)
    assert meta.calls("/me/messages") == []  # returning answers no backlog
    say("plain please")  # a new message after the return
    assert [m["body"]["message"]["text"] for m in meta.calls("/me/messages")] == ["Hello"]
    assert label().desired is False


# --- T06: label order ------------------------------------------------------------------------


def test_delayed_add_after_a_remove_does_not_undo_it(meta, mapped, catalog):
    say("nothing matches this")
    resolve(catalog)
    add_job, remove_job = label_jobs()
    sql("UPDATE jobs SET due_at = now() WHERE kind = 'label_sync'")
    tasks.run_job(remove_job)  # the remove runs first
    tasks.run_job(add_job)  # the delayed add finds nothing to do
    assert not assigned(meta, mapped["HUMAN_NEEDED"])
    assert [c["method"] for c in meta.calls("/label")] == ["DELETE"]
    row = label()
    assert (row.desired, row.observed, row.observed_seq, row.sync_status) == (
        False,
        False,
        2,
        "synced",
    )


def test_an_old_job_applies_the_latest_value(meta, mapped, catalog):
    say("nothing matches this")
    resolve(catalog)
    add_job, remove_job = label_jobs()
    sql("UPDATE jobs SET due_at = now() WHERE kind = 'label_sync'")
    tasks.run_job(add_job)  # runs after the remove was decided: it removes
    assert [c["method"] for c in meta.calls("/label")] == ["DELETE"]
    tasks.run_job(remove_job)  # already applied: no second call
    assert len(meta.calls("/label")) == 1
    assert label().observed_seq == 2


def test_staff_labels_are_never_touched(meta, mapped, catalog):
    meta.configure(labels=["VIP"])
    vip = next(i for i, n in meta.state()["labels"].items() if n == "VIP")
    meta_graph.graph(flow.PAGE).add_label(vip, "u1")  # staff tagged the contact
    say("nothing matches this")
    resolve(catalog)
    run_jobs("label_sync")
    assert assigned(meta, vip)
    assert not assigned(meta, mapped["HUMAN_NEEDED"])


def test_unmapped_label_job_does_nothing(meta, mapped, catalog):
    say("nothing matches this")
    sql("DELETE FROM page_labels WHERE label_key = 'HUMAN_NEEDED'")
    run_jobs("label_sync")
    assert meta.calls("/label") == []
    assert label().sync_status == "pending"


def test_reconcile_restarts_a_stuck_sync(meta, mapped, catalog):
    say("nothing matches this")
    assert reconcile_labels() == 0  # its job is still pending
    sql("UPDATE jobs SET status = 'failed' WHERE kind = 'label_sync'")
    assert reconcile_labels() == 1
    assert reconcile_labels() == 0  # the new job is live
    run_jobs("label_sync")
    assert label().sync_status == "synced"


# --- T16: review -----------------------------------------------------------------------------


def test_each_sent_reply_gets_one_review_item(meta, catalog):
    say("plain please")
    o = outbound()
    post(wh.bot_echo("u1", "Hello", metadata=f"ob:{o.id}"))  # the echo confirms it again
    [item] = review_items()
    assert (item.outbound_id, item.status, item.verdict) == (o.id, "open", None)


def test_nothing_unsent_is_reviewed(meta, catalog):
    say("nothing matches this")
    meta.script({"path": "/me/messages", "code": 100})
    say("plain please", psid="u2")
    assert review_items() == []


def test_sample_mode_never_blocks_a_send(meta, catalog):
    sql("UPDATE settings SET value = '\"sample\"' WHERE key = 'review_mode'")
    sql("UPDATE settings SET value = '0' WHERE key = 'review_sample_percent'")
    say("plain please")
    assert outbound().status == "sent"
    assert review_items() == []


def test_verdict_and_handoff_from_review(meta, catalog):
    say("plain please")
    [item] = review_items()
    user = staff(catalog)
    with transaction() as session:
        review.record_verdict(session, item.id, "correct", user)
    with pytest.raises(review.ReviewError, match="judged wrong"), transaction() as session:
        review.handoff_from_review(session, item.id, user)
    with transaction() as session:
        review.record_verdict(session, item.id, "wrong_message", user, "  meant the video  ")
        handoff = review.handoff_from_review(session, item.id, user)
    done = review_items()[0]
    assert (done.status, done.verdict, done.note, done.reviewer_id) == (
        "done",
        "wrong_message",
        "meant the video",
        user,
    )
    assert done.reviewed_at is not None
    assert open_handoff_reasons() == ["REVIEW_FLAGGED"]
    assert conv().ownership == "human"
    audit = sql(
        "SELECT action FROM audit_log WHERE target_type = 'review_item' AND target_id = :i "
        "ORDER BY id",
        i=str(item.id),
    ).scalars()
    assert list(audit) == ["review_verdict", "review_verdict", "review_handoff"]
    assert handoff == handoff_id()


def test_review_errors(meta, catalog):
    say("plain please")
    [item] = review_items()
    with pytest.raises(review.ReviewError, match="unknown verdict"), transaction() as session:
        review.record_verdict(session, item.id, "great", None)
    with pytest.raises(review.ReviewError, match="no review item"), transaction() as session:
        review.record_verdict(session, -1, "correct", None)
    with pytest.raises(review.ReviewError, match="no review item"), transaction() as session:
        review.handoff_from_review(session, -1, None)


# --- LINK_SENT -------------------------------------------------------------------------------


def test_link_message_sets_the_label_and_one_milestone(meta, mapped, catalog):
    say("send the link")
    o = outbound()
    assert o.status == "sent"
    assert label("LINK_SENT").desired is True
    milestone = sql("SELECT * FROM milestones WHERE kind = 'LINK_SENT'").one()
    assert (milestone.conversation_id, milestone.evidence) == (conv().id, f"outbound:{o.id}")
    say("send the link")
    assert sql("SELECT count(*) FROM milestones WHERE kind = 'LINK_SENT'").scalar() == 1
    run_jobs("label_sync")
    assert assigned(meta, mapped["LINK_SENT"])


def test_other_messages_set_no_link_label(meta, mapped, catalog):
    say("plain please")
    assert outbound().status == "sent"
    assert label("LINK_SENT") is None


def test_reconcile_skips_a_job_that_already_exists(meta, mapped, catalog, monkeypatch):
    say("nothing matches this")
    sql("UPDATE jobs SET status = 'failed' WHERE kind = 'label_sync'")
    from app.handoff import labels as labels_module

    monkeypatch.setattr(labels_module, "create_job", lambda *args: None)  # a same-second rerun
    assert reconcile_labels() == 1
    assert sql("SELECT count(*) FROM jobs WHERE kind = 'label_sync'").scalar() == 1


# --- review fixes: races and statuses --------------------------------------------------------


def run_label_job(job_id):
    sql("UPDATE jobs SET due_at = now() WHERE id = :j", j=job_id)
    tasks.run_job(job_id)


def test_a_stale_success_forces_a_fresh_sync(meta, mapped, catalog, monkeypatch):
    from app.handoff import labels as labels_module

    say("nothing matches this")  # job 1: add
    real, inner = labels_module._apply, []

    def slow_add(page_id, graph_id, psid, desired):
        if not inner:  # while job 1's add is in flight, staff resolve and job 2 removes
            inner.append(True)
            resolve(catalog)
            run_label_job(label_jobs()[1])
        return real(page_id, graph_id, psid, desired)  # job 1's add lands after the remove

    monkeypatch.setattr(labels_module, "_apply", slow_add)
    run_label_job(label_jobs()[0])
    assert assigned(meta, mapped["HUMAN_NEEDED"])  # Meta now has the wrong state ...
    row = label()
    assert (row.sync_status, row.observed_seq) == ("pending", None)  # ... and we know it
    monkeypatch.setattr(labels_module, "_apply", real)
    run_jobs("label_sync")
    assert not assigned(meta, mapped["HUMAN_NEEDED"])
    assert (label().sync_status, label().observed_seq) == ("synced", 2)


def test_a_stale_failure_never_marks_a_synced_label(meta, mapped, catalog, monkeypatch):
    from app.handoff import labels as labels_module

    say("nothing matches this")
    real, inner = labels_module._apply, []

    def failing_add(page_id, graph_id, psid, desired):
        if not inner:
            inner.append(True)
            resolve(catalog)
            run_label_job(label_jobs()[1])
            return httpx.Response(400, json={"error": {"code": 200}})
        return real(page_id, graph_id, psid, desired)

    monkeypatch.setattr(labels_module, "_apply", failing_add)
    run_label_job(label_jobs()[0])
    row = label()
    assert (row.sync_status, row.observed_seq, row.last_error) == ("synced", 2, None)


@pytest.mark.parametrize(
    ("step", "status"),
    [
        ({"code": 551}, "failed"),  # this contact blocked or left: no admin alert
        ({"code": 10, "subcode": 2018065}, "failed"),
        ({"code": 100}, "failed_permission"),  # an unknown label: an admin must re-map
        ({"code": 190}, "failed_permission"),
    ],
)
def test_failure_statuses(meta, mapped, catalog, step, status):
    say("nothing matches this")
    meta.script({"path": "/label", **step})
    run_jobs("label_sync")
    assert label().sync_status == status


def test_sync_tool_requeues_permission_failures(meta, mapped, catalog):
    say("nothing matches this")
    meta.script({"path": "/label", "code": 200})
    run_jobs("label_sync")
    assert label().sync_status == "failed_permission"
    assert reconcile_labels() == 0  # not retried on its own
    assert labels_tool.sync(flow.PAGE)["requeued"] == 1  # the admin fixed the permission
    assert reconcile_labels() == 1
    run_jobs("label_sync")
    assert label().sync_status == "synced"


def test_unmapped_and_disabled_labels_are_not_reconciled(meta, mapped, catalog):
    say("nothing matches this")
    sql("UPDATE jobs SET status = 'failed' WHERE kind = 'label_sync'")
    sql("UPDATE label_definitions SET enabled = false WHERE key = 'HUMAN_NEEDED'")
    assert reconcile_labels() == 0
    sql("UPDATE label_definitions SET enabled = true WHERE key = 'HUMAN_NEEDED'")
    sql("DELETE FROM page_labels WHERE label_key = 'HUMAN_NEEDED'")  # unmapped on the Page
    assert reconcile_labels() == 0
    sql("UPDATE label_definitions SET enabled = true WHERE key = 'HUMAN_NEEDED'")


def test_disabled_label_job_does_nothing(meta, mapped, catalog):
    say("nothing matches this")
    sql("UPDATE label_definitions SET enabled = false WHERE key = 'HUMAN_NEEDED'")
    try:
        run_jobs("label_sync")
    finally:
        sql("UPDATE label_definitions SET enabled = true WHERE key = 'HUMAN_NEEDED'")
    assert meta.calls("/label") == []


def test_sync_tool_unmaps_a_label_gone_from_the_page(meta):
    sql("INSERT INTO page_labels VALUES (:p, 'CONVERTED', 'deleted_label')", p=flow.PAGE)
    labels_tool.sync(flow.PAGE)
    assert "CONVERTED" not in label_ids()


def test_a_stale_retryable_error_is_not_retried(meta, mapped, catalog, monkeypatch):
    from app.handoff import labels as labels_module

    say("nothing matches this")
    real, inner = labels_module._apply, []

    def timing_out_add(page_id, graph_id, psid, desired):
        if not inner:
            inner.append(True)
            resolve(catalog)
            run_label_job(label_jobs()[1])
            return httpx.Response(500)
        return real(page_id, graph_id, psid, desired)

    monkeypatch.setattr(labels_module, "_apply", timing_out_add)
    run_label_job(label_jobs()[0])
    assert label().sync_status == "synced"
    statuses = sql("SELECT status FROM jobs WHERE kind = 'label_sync' ORDER BY id").scalars()
    assert list(statuses) == ["done", "done"]  # the stale job did not retry
