"""Sending through the fake Meta Graph API (plan S9.8: T03, T09, T14, and the result table).

Each test drives the real flow: signed webhook, decide job, send job. Meta is the S2 fake.
"""

import logging
import time

import pytest

from app.db.session import transaction
from app.jobs import tasks
from app.jobs.locks import conversation_lock
from app.messages import versions
from app.meta import graph as meta_graph
from app.sending import dispatch, profile, reconcile
from app.webhook.main import app as webhook_app
from tests.support import flow
from tests.support import webhook as wh
from tests.support.flow import conv, decisions, open_handoff_reasons, outbound, post, run_jobs, sql
from tests.support.servers import serve

NAME_SI = "නිමල්"

SPECS = {
    "T_HELLO": {
        "variants": {
            "si-Latn": {"text": "Hari {first_name}, link eka", "text_no_name": "Hari, link eka"},
            "en": {"text": "Hi {first_name}, here", "text_no_name": "Hi, here"},
        },
        "triggers": [{"phrase": "hello there"}, {"phrase": "link eka ewanna"}],
        "buttons": [
            {
                "button_id": "T_MORE",
                "labels": {"si-Latn": "Thawa", "en": "More"},
                "target_key": "T_PLAIN",
            }
        ],
    },
    "T_PLAIN": {
        "variants": {"si-Latn": {"text": "Menna https://get.test/app"}, "en": {"text": "Here"}},
        "triggers": [{"phrase": "plain please"}],
    },
}


@pytest.fixture(autouse=True)
def flow_db(monkeypatch):
    monkeypatch.setattr(tasks, "publish", lambda *args: True)
    with flow.cleaned():
        yield


@pytest.fixture
def meta(fake_meta, monkeypatch):
    client = meta_graph.Graph(fake_meta.url, "v23.0", "test-page-token", flow.PAGE)
    monkeypatch.setattr(meta_graph, "graph", lambda page_id: client)
    return fake_meta


@pytest.fixture
def catalog():
    return flow.make_catalog(SPECS)


def sends(meta):
    return meta.calls("/me/messages")


def say(text, psid="u1", **kwargs):
    post(wh.text(psid, text, **kwargs))
    run_jobs("decide", "send")


def decided(text, psid="u1"):
    """Post and decide, but do not send yet."""
    post(wh.text(psid, text))
    run_jobs("decide")
    o = outbound(psid)
    assert o.status == "queued"
    return o


def handed_off(reason, psid="u1", status=None):
    assert reason in open_handoff_reasons(psid)
    assert conv(psid).ownership == "human"
    d = decisions(psid)[-1]
    assert (d.status, d.handoff_reason) == ("handed_off", reason)
    if status:
        assert outbound(psid).status == status


def crash(*args):
    raise RuntimeError("worker died after the Send API call")


# --- success -------------------------------------------------------------------------------


def test_end_to_end_within_the_time_budget(meta, catalog):
    start = time.monotonic()
    post(wh.text("u1", "plain please"))
    while not sends(meta) and time.monotonic() - start < 10:
        run_jobs("decide", "send", now=False)  # honours the 1.5 s debounce
        time.sleep(0.05)
    elapsed = time.monotonic() - start
    assert sends(meta), "nothing was sent"
    assert elapsed < 10  # REL-03: a reply within 10 s, debounce included

    [call] = sends(meta)
    o = outbound()
    assert call["headers"]["authorization"] == "Bearer test-page-token"
    assert call["path"] == "/v23.0/me/messages"
    assert call["body"] == {
        "recipient": {"id": "u1"},
        "messaging_type": "RESPONSE",
        "message": {"text": "Here", "metadata": f"ob:{o.id}"},
    }
    assert (o.status, o.rendered_text, o.used_name) == ("sent", "Here", False)
    assert o.meta_mid.startswith("m_sent_") and o.accepted_at and o.message_version_id
    assert decisions()[-1].status == "sent"
    c = conv()
    assert (c.last_bot_message_id, c.ownership) == (catalog["T_PLAIN"], "bot")
    assert c.last_bot_sent_at == o.accepted_at


def test_quick_replies_in_the_reply_language(meta, catalog):
    say("hello there")
    message = sends(meta)[0]["body"]["message"]
    assert message["quick_replies"] == [
        {"content_type": "text", "title": "More", "payload": "BTN:T_MORE"}
    ]


def test_the_meta_echo_reaches_the_webhook_and_is_matched(meta, catalog):
    with serve(webhook_app) as url:
        meta.configure(echo_url=f"{url}/webhooks/meta")
        say("plain please")
        for _ in range(100):
            if sql("SELECT count(*) FROM events WHERE kind = 'echo_bot'").scalar():
                break
            time.sleep(0.05)
    echo = sql("SELECT * FROM events WHERE kind = 'echo_bot'").one()
    o = outbound()
    assert (echo.echo_metadata, echo.mid, echo.actionable) == (f"ob:{o.id}", o.meta_mid, False)
    assert o.status == "sent"
    assert conv().ownership == "bot"  # our own echo is not a staff takeover


# --- T03: only the current version of an enabled message ----------------------------------


def test_sends_the_current_version(meta, catalog):
    o = decided("plain please")
    data = {
        "description": "",
        "model_available": False,
        "variants": {"si-Latn": {"text": "Aluth https://get.test/app"}, "en": {"text": "New"}},
        "triggers": [{"phrase": "plain please"}],
    }
    with transaction() as session:
        new = versions.save_version(session, catalog["T_PLAIN"], data, catalog["user"]).id
    run_jobs("send")
    assert sends(meta)[0]["body"]["message"]["text"] == "New"
    assert (outbound().id, outbound().message_version_id) == (o.id, new)


def test_message_disabled_before_sending(meta, catalog):
    decided("plain please")
    sql("UPDATE messages SET status = 'disabled' WHERE key = 'T_PLAIN'")
    run_jobs("send")
    assert sends(meta) == []
    handed_off("MESSAGE_DISABLED", status="cancelled")


def test_variant_removed_before_sending(meta, catalog):
    decided("plain please")
    sql(
        "UPDATE message_versions SET variants = variants - 'en' "
        "WHERE id = (SELECT current_version_id FROM messages WHERE key = 'T_PLAIN')"
    )
    run_jobs("send")
    assert sends(meta) == []
    handed_off("NO_VARIANT", status="cancelled")


# --- gates between decision and send --------------------------------------------------------


def test_new_message_before_sending_cancels_without_handoff(meta, catalog):
    decided("plain please")
    post(wh.text("u1", "one more thing"))  # its own decide job is not run yet
    run_jobs("send")
    assert sends(meta) == []
    assert (outbound().status, decisions()[-1].status) == ("cancelled", "superseded")
    assert conv().ownership == "bot"


def test_staff_takeover_before_sending(meta, catalog):
    decided("plain please")
    post(wh.staff_echo("u1", "staff here"))
    run_jobs("send")
    assert sends(meta) == []
    assert outbound().status == "cancelled"
    assert "STAFF_TAKEOVER" in open_handoff_reasons()


def test_takeover_after_the_send_job_was_queued(meta, catalog):
    decided("plain please")
    sql("UPDATE conversations SET ownership = 'human' WHERE psid = 'u1'")  # as if mid-flight
    run_jobs("send")
    assert sends(meta) == []
    assert (outbound().status, decisions()[-1].status) == ("cancelled", "cancelled")


@pytest.mark.parametrize(
    ("kind", "reason"), [("MANUAL_PAUSE", "MANUAL_PAUSE"), ("BUDGET", "BUDGET_PAUSED")]
)
def test_blocker_opened_before_sending(meta, catalog, kind, reason):
    decided("plain please")
    sql("INSERT INTO automation_blockers (kind, details) VALUES (:k, 'test')", k=kind)
    run_jobs("send")
    assert sends(meta) == []
    handed_off(reason, status="cancelled")


def test_old_turn_is_never_sent(meta, catalog):
    decided("plain please")
    sql("UPDATE events SET meta_ts = now() - interval '6 minutes' WHERE kind = 'text'")
    run_jobs("send")
    assert sends(meta) == []
    handed_off("STALE_MESSAGE", status="cancelled")


def test_outside_the_24_hour_window(meta, catalog):
    decided("plain please")
    sql("UPDATE conversations SET last_inbound_at = now() - interval '25 hours'")
    run_jobs("send")
    assert sends(meta) == []
    handed_off("STALE_MESSAGE", status="cancelled")


def test_attachment_pending_wins(meta, catalog):
    decided("plain please")
    sql("UPDATE conversations SET pending_attachment = true")
    run_jobs("send")
    assert sends(meta) == []
    handed_off("UNSUPPORTED_ATTACHMENT", status="cancelled")


def test_busy_conversation_waits_without_using_an_attempt(meta, catalog):
    decided("plain please")
    job_id = sql("SELECT id FROM jobs WHERE kind = 'send'").scalar()
    sql("UPDATE jobs SET due_at = now() WHERE id = :j", j=job_id)
    with transaction() as holder:
        assert conversation_lock(holder, conv().id)
        tasks.run_job(job_id)
    job = sql("SELECT status, attempts FROM jobs WHERE id = :j", j=job_id).one()
    assert tuple(job) == ("pending", 0)
    run_jobs("send")
    assert outbound().status == "sent"


# --- T09: results and uncertain sends ------------------------------------------------------


def test_crash_after_the_call_never_resends_and_the_echo_confirms(meta, catalog, monkeypatch):
    o = decided("plain please")
    with monkeypatch.context() as m:
        m.setattr(dispatch, "apply_result", crash)
        run_jobs("send")  # crashes, then the retried job must not send again
    assert outbound().status == "dispatching"
    assert len(sends(meta)) == 1
    assert sql("SELECT status FROM jobs WHERE kind = 'send'").scalar() == "done"
    post(wh.bot_echo("u1", "Here", metadata=f"ob:{o.id}", mid="m_echo"))
    assert (outbound().status, outbound().meta_mid) == ("sent", "m_echo")
    assert decisions()[-1].status == "sent"


def test_crash_without_an_echo_goes_to_staff(meta, catalog, monkeypatch):
    decided("plain please")
    with monkeypatch.context() as m:
        m.setattr(dispatch, "apply_result", crash)
        run_jobs("send")
    assert reconcile.resolve_dispatching_sends()["stuck"] == 0  # not yet 60 s
    sql("UPDATE outbound_messages SET dispatched_at = now() - interval '61 seconds'")
    assert reconcile.resolve_dispatching_sends()["stuck"] == 1
    assert outbound().status == "uncertain"
    assert reconcile.resolve_dispatching_sends()["uncertain"] == 0  # echo grace: 120 s
    sql("UPDATE outbound_messages SET dispatched_at = now() - interval '121 seconds'")
    assert reconcile.resolve_dispatching_sends()["uncertain"] == 1
    handed_off("SEND_UNCERTAIN", status="uncertain")
    assert reconcile.resolve_dispatching_sends()["uncertain"] == 0  # handed off once
    assert len(sends(meta)) == 1


def test_late_echo_after_the_handoff_still_records_the_send(meta, catalog):
    o = decided("plain please")
    meta.script({"path": "/me/messages", "status": 500})
    run_jobs("send")
    sql("UPDATE outbound_messages SET dispatched_at = now() - interval '121 seconds'")
    reconcile.resolve_dispatching_sends()
    post(wh.bot_echo("u1", "Here", metadata=f"ob:{o.id}"))
    assert outbound().status == "sent"


@pytest.mark.parametrize(
    ("step", "reason"),
    [({"status": 500}, "http_500"), ({"status": 502}, "http_502"),
     ({"body": {"recipient_id": "u1"}}, "no_message_id")],
)  # fmt: skip
def test_maybe_sent_is_uncertain(meta, catalog, step, reason):
    decided("plain please")
    meta.script({"path": "/me/messages", **step})
    run_jobs("send")
    assert (outbound().status, outbound().error_code) == ("uncertain", reason)
    assert conv().ownership == "bot"  # until the echo grace ends
    assert sql("SELECT status FROM jobs WHERE kind = 'send'").scalar() == "done"


def test_timeout_is_uncertain(meta, catalog, monkeypatch):
    monkeypatch.setattr(meta_graph, "SEND_TIMEOUT", 0.3)
    decided("plain please")
    meta.script({"path": "/me/messages", "timeout": True})
    run_jobs("send")
    assert (outbound().status, outbound().error_code) == ("uncertain", "ReadTimeout")


def test_rate_limit_retries_through_every_gate(meta, catalog):
    decided("plain please")
    meta.script({"path": "/me/messages", "code": 4}, {"path": "/me/messages", "code": 613})
    run_jobs("send")
    job = sql("SELECT status, attempts, last_error FROM jobs WHERE kind = 'send'").one()
    assert tuple(job) == ("done", 1, "rate_limit")  # throttling used no attempt
    assert len(sends(meta)) == 3
    assert outbound().status == "sent"


def test_rate_limit_retry_after_the_deadline_hands_off(meta, catalog):
    decided("plain please")
    meta.script({"path": "/me/messages", "code": 17})
    run_jobs("send", now=False)
    assert outbound().status == "queued"
    sql("UPDATE events SET meta_ts = now() - interval '6 minutes' WHERE kind = 'text'")
    run_jobs("send")
    assert len(sends(meta)) == 1
    handed_off("STALE_MESSAGE", status="cancelled")


def test_temporary_error_three_times_then_staff(meta, catalog):
    decided("plain please")
    meta.script(*[{"path": "/me/messages", "code": 1200}] * 3)
    run_jobs("send")
    assert len(sends(meta)) == 3
    handed_off("SEND_FAILED", status="failed")


def test_temporary_error_then_success(meta, catalog):
    decided("plain please")
    meta.script({"path": "/me/messages", "code": 1200})
    run_jobs("send")
    assert (len(sends(meta)), outbound().status) == (2, "sent")


@pytest.mark.parametrize(
    ("step", "reason"),
    [
        ({"code": 10, "subcode": 2018278}, "STALE_MESSAGE"),
        ({"code": 551}, "SEND_FAILED"),
        ({"code": 100}, "SEND_FAILED"),
    ],
)
def test_permanent_rejection_goes_to_staff(meta, catalog, step, reason):
    decided("plain please")
    meta.script({"path": "/me/messages", **step})
    run_jobs("send")
    handed_off(reason, status="failed")
    assert len(sends(meta)) == 1


@pytest.mark.parametrize(
    ("code", "blocker"), [(190, "META_AUTH"), (10, "META_PERMISSION"), (200, "META_PERMISSION")]
)
def test_token_or_permission_error_pauses_everything(meta, catalog, code, blocker):
    decided("plain please")
    meta.script({"path": "/me/messages", "code": code})
    run_jobs("send")
    handed_off("SEND_FAILED", status="failed")
    row = sql("SELECT kind, details FROM automation_blockers WHERE resolved_at IS NULL").one()
    assert row.kind == blocker and f"code={code}" in row.details
    say("plain please", psid="u2")  # every later turn now goes to staff
    handed_off("MANUAL_PAUSE", psid="u2")
    assert len(sends(meta)) == 1


def test_echo_with_bad_or_foreign_metadata_is_ignored(meta, catalog):
    o = decided("plain please")
    post(wh.bot_echo("u1", "x", metadata="ob:nope"), wh.bot_echo("u1", "y", metadata="other"))
    post(wh.bot_echo("u2", "z", metadata=f"ob:{o.id}"))  # another conversation
    assert outbound().status == "queued"


def test_orphaned_reply_goes_to_staff(meta, catalog):
    decided("plain please")
    sql("UPDATE jobs SET status = 'failed' WHERE kind = 'send'")  # its job died
    assert reconcile.resolve_dispatching_sends()["orphans"] == 0  # not past the deadline yet
    sql("UPDATE decisions SET created_at = now() - interval '7 minutes'")
    assert reconcile.resolve_dispatching_sends()["orphans"] == 1
    handed_off("SEND_FAILED", status="failed")
    assert outbound().error_code == "send_job_lost"


# --- T14: names ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("profile_name", "text", "used"),
    [
        (NAME_SI, f"Hari {NAME_SI}, link eka", True),  # Sinhala script, as written
        ("Nimal", "Hari Nimal, link eka", True),
        ("Nimal 😀", "Hari, link eka", False),
        ("Nimal1", "Hari, link eka", False),
        (None, "Hari, link eka", False),  # the profile has no first name
    ],
)
def test_name_from_the_profile(meta, catalog, caplog, profile_name, text, used):
    caplog.set_level(logging.DEBUG)
    if profile_name:
        meta.configure(profiles={"u1": profile_name})
    say("link eka ewanna")
    assert sends(meta)[0]["body"]["message"]["text"] == text
    assert outbound().used_name is used
    assert conv().first_name_at is not None
    if profile_name:
        assert profile_name not in caplog.text  # never in logs (NAME-02)


def test_failed_lookup_sends_the_no_name_version(meta, catalog):
    meta.configure(profiles={"u1": "Nimal"})
    meta.script({"path": "/u1", "status": 500})
    say("link eka ewanna")
    assert sends(meta)[0]["body"]["message"]["text"] == "Hari, link eka"
    c = conv()
    assert (c.first_name, c.first_name_at is not None) == (None, True)  # not asked again


def test_slow_profile_does_not_delay_the_reply(meta, catalog):
    meta.configure(profiles={"u1": "Nimal"})
    meta.script({"path": "/u1", "delay": 3})
    decided("link eka ewanna")
    start = time.monotonic()
    run_jobs("send")
    assert time.monotonic() - start < 3  # the 2 s lookup gave up first
    assert sends(meta)[0]["body"]["message"]["text"] == "Hari, link eka"


def test_name_is_looked_up_once(meta, catalog):
    meta.configure(profiles={"u1": "Nimal"})
    say("link eka ewanna")
    say("hello there")
    assert len(sends(meta)) == 2
    assert len(meta.calls("/u1")) == 1


def test_no_lookup_when_the_reply_has_no_name(meta, catalog):
    say("plain please")
    assert meta.calls("/u1") == []
    assert conv().first_name_at is None


def test_profile_fetch_job(meta, catalog):
    meta.configure(profiles={"u1": "Nimal"})
    post(wh.text("u1", "nothing matches this"))
    run_jobs("profile_fetch")
    c = conv()
    assert (c.first_name, c.first_name_at is not None) == ("Nimal", True)
    sql("UPDATE jobs SET status = 'pending', attempts = 0 WHERE kind = 'profile_fetch'")
    run_jobs("profile_fetch")  # within 30 days: no second call
    assert len(meta.calls("/u1")) == 1


def test_profile_fetch_failure_stores_only_the_time(meta, catalog):
    meta.script({"path": "/u1", "code": 100})
    post(wh.text("u1", "nothing matches this"))
    run_jobs("profile_fetch")
    c = conv()
    assert (c.first_name, c.first_name_at is not None) == (None, True)
    assert sql("SELECT status FROM jobs WHERE kind = 'profile_fetch'").scalar() == "done"


def test_refresh_profiles(meta, catalog):
    post(wh.text("u1", "a"), wh.text("u2", "b"), wh.text("u3", "c"))
    sql(
        "UPDATE conversations SET first_name_at = now() - interval '31 days' "
        "WHERE psid IN ('u1', 'u2')"
    )
    sql("UPDATE conversations SET last_inbound_at = now() - interval '40 days' WHERE psid = 'u2'")
    before = sql("SELECT count(*) FROM jobs WHERE kind = 'profile_fetch'").scalar()
    assert profile.refresh_profiles() == 1  # u1 only: u2 is inactive, u3 was never looked up
    keys = sql("SELECT idempotency_key FROM jobs WHERE kind = 'profile_fetch'").scalars().all()
    assert len(keys) == before + 1
    assert any(k.startswith(f"profile:{conv('u1').id}:") for k in keys)
    assert profile.refresh_profiles() == 1  # the same day: no second job
    assert sql("SELECT count(*) FROM jobs WHERE kind = 'profile_fetch'").scalar() == len(keys)


# --- races -----------------------------------------------------------------------------------


def test_echo_arriving_before_the_response_is_recorded(meta, catalog, monkeypatch):
    o = decided("plain please")
    real = dispatch.send

    def send_then_echo(ready):
        result = real(ready)
        post(wh.bot_echo("u1", "Here", metadata=ready.metadata, mid="m_echo_first"))
        return result

    monkeypatch.setattr(dispatch, "send", send_then_echo)
    run_jobs("send")
    row = outbound()
    assert (row.id, row.status, row.meta_mid) == (o.id, "sent", "m_echo_first")
    assert sql("SELECT status FROM jobs WHERE kind = 'send'").scalar() == "done"


def test_sweeper_moved_the_reply_on_during_the_call(meta, catalog, monkeypatch):
    decided("plain please")
    meta.script({"path": "/me/messages", "status": 500})
    real = dispatch.send

    def slow_send(ready):
        result = real(ready)
        sql("UPDATE outbound_messages SET status = 'uncertain', error_code = 'worker_lost'")
        return result

    monkeypatch.setattr(dispatch, "send", slow_send)
    run_jobs("send")
    # Still uncertain; Meta's own answer is recorded over the sweeper's note.
    assert (outbound().status, outbound().error_code) == ("uncertain", "http_500")


def test_definite_answer_after_the_sweeper_marked_it_uncertain(meta, catalog, monkeypatch):
    decided("plain please")
    meta.script({"path": "/me/messages", "code": 190})
    real = dispatch.send

    def slow_send(ready):
        result = real(ready)
        sql("UPDATE outbound_messages SET status = 'uncertain', error_code = 'worker_lost'")
        return result

    monkeypatch.setattr(dispatch, "send", slow_send)
    run_jobs("send")
    handed_off("SEND_FAILED", status="failed")
    assert sql("SELECT kind FROM automation_blockers WHERE resolved_at IS NULL").scalar() == (
        "META_AUTH"
    )


def test_result_is_kept_when_the_claim_was_lost(meta, catalog, monkeypatch):
    decided("plain please")
    real = dispatch.send

    def send_while_another_worker_claims(ready):
        result = real(ready)
        sql("UPDATE jobs SET attempts = attempts + 1 WHERE kind = 'send'")  # a newer claim
        return result

    monkeypatch.setattr(dispatch, "send", send_while_another_worker_claims)
    run_jobs("send", now=False)
    assert outbound().status == "sent"  # recorded although this worker lost the job
    assert sql("SELECT status FROM jobs WHERE kind = 'send'").scalar() == "claimed"


def test_policy_subcode_fails_one_reply_without_a_pause(meta, catalog):
    decided("plain please")
    meta.script({"path": "/me/messages", "code": 10, "subcode": 2018065})
    run_jobs("send")
    handed_off("SEND_FAILED", status="failed")
    assert sql("SELECT count(*) FROM automation_blockers WHERE resolved_at IS NULL").scalar() == 0


def test_hand_off_skips_a_reply_that_was_resolved_meanwhile(meta, catalog):
    o = decided("plain please")
    reconcile._hand_off_once(o.id, conv().id, "uncertain", "SEND_UNCERTAIN")
    assert outbound().status == "queued"
    assert open_handoff_reasons() == []


def test_refresh_without_a_name_keeps_the_stored_name(meta, catalog):
    post(wh.text("u1", "nothing matches this"))
    sql("UPDATE conversations SET first_name = 'Nimal', first_name_at = now() - interval '31 days'")
    run_jobs("profile_fetch")  # the profile now hides the first name
    c = conv()
    assert c.first_name == "Nimal"
    assert c.first_name_at is not None


def test_malformed_profile_response(meta, catalog):
    meta.script({"path": "/u1", "body": "not an object"})
    say("link eka ewanna")
    assert sends(meta)[0]["body"]["message"]["text"] == "Hari, link eka"
    assert (conv().first_name, conv().first_name_at is not None) == (None, True)


def test_echo_wins_over_an_error_reply(meta, catalog, monkeypatch):
    decided("plain please")
    meta.script({"path": "/me/messages", "status": 502})
    real = dispatch.send

    def echo_then_error(ready):
        result = real(ready)  # Meta answered 502 ...
        post(wh.bot_echo("u1", "Here", metadata=ready.metadata, mid="m_echo"))  # ... but sent it
        return result

    monkeypatch.setattr(dispatch, "send", echo_then_error)
    run_jobs("send")
    assert (outbound().status, outbound().meta_mid) == ("sent", "m_echo")
