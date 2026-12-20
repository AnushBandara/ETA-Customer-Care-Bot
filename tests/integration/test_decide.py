"""Rules routing through the webhook (plan S8.5: T02, T04, T13, and the phase A gates).

Each test posts signed webhook events, then runs the due decide jobs with run_job, as a
worker would. No model or Graph call happens in phase A, so no fake server is needed.
"""

import threading
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.db.session import transaction
from app.jobs import tasks
from app.jobs.locks import conversation_lock
from app.messages import versions
from app.routing import decide as decide_module
from app.routing.triggers import AMBIGUOUS, find_trigger
from tests.support import flow
from tests.support import webhook as wh
from tests.support.flow import PAGE, conv, decisions, post, sql


@pytest.fixture(autouse=True)
def flow_db():
    with flow.cleaned():
        yield


@pytest.fixture(autouse=True)
def published(monkeypatch):
    calls = []
    monkeypatch.setattr(tasks, "publish", lambda *args: calls.append(args) or True)
    return calls


EVERY = {"si": {"text": "හරි"}, "si-Latn": {"text": "Hari"}, "en": {"text": "Sure"}}
SPECS = {
    # Asks whether the customer wants the link. Its button sends T_SEND.
    "T_OFFER": {
        "variants": EVERY,
        "triggers": [{"phrase": "link denna puluwanda"}],
        "buttons": [
            {
                "button_id": "T_YES",
                "labels": {"si": "ඔව්", "si-Latn": "Ow", "en": "Yes"},
                "target_key": "T_SEND",
            }
        ],
    },
    "T_SEND": {
        "variants": {
            "si": {"text": "මෙන්න https://get.test/app"},
            "si-Latn": {"text": "Menna https://get.test/app"},
            "en": {"text": "Here it is https://get.test/app"},
        },
        "triggers": [
            {"phrase": "link eka ewanna", "language": "si-Latn"},
            {"phrase": "ලින්ක් එක එවන්න", "language": "si"},
            {"phrase": "send me the link", "language": "en"},
            {"phrase": "hari", "after_key": "T_OFFER", "window_min": 30},
        ],
    },
    "T_STEPS": {"variants": {"en": {"text": "Step 1"}}, "triggers": [{"phrase": "steps"}]},
    "T_ANY": {"variants": EVERY, "triggers": [{"phrase": "link"}]},
}


@pytest.fixture
def catalog() -> dict[str, int]:
    return flow.make_catalog(SPECS)


def decide_all():
    flow.run_jobs("decide")


def say(body, psid="u1", **kwargs):
    post(wh.text(psid, body, **kwargs))
    decide_all()


def tap(item):
    post(item)
    decide_all()


def new_conversation(psid="u1", language=None, last_bot=None, minutes_ago=1):
    """A conversation as S9 would leave it after sending `last_bot`."""
    sql(
        "INSERT INTO conversations (page_id, psid, language, language_reason, "
        "last_bot_message_id, last_bot_sent_at) VALUES (:p, :u, :l, 'detected', :m, "
        "CASE WHEN CAST(:m AS bigint) IS NULL THEN NULL "
        "ELSE now() - make_interval(mins => :n) END)",
        p=PAGE,
        u=psid,
        l=language,
        m=last_bot,
        n=minutes_ago,
    )


def selected(key, language, path="rule", psid="u1"):
    d = decisions(psid)[-1]
    assert (d.status, d.path, d.message_key, d.language) == ("selected", path, key, language), d
    outbound = sql("SELECT * FROM outbound_messages WHERE decision_id = :d", d=d.id).one()
    assert (outbound.status, outbound.language) == ("queued", language)
    job = sql("SELECT * FROM jobs WHERE idempotency_key = :k", k=f"send:{outbound.id}").one()
    assert (job.kind, job.queue, job.ref_id, job.status) == ("send", "send", outbound.id, "pending")
    assert conv(psid).ownership == "bot"
    return d


def handed_off(reason, psid="u1"):
    d = decisions(psid)[-1]
    assert (d.status, d.path, d.handoff_reason, d.message_id) == (
        "handed_off",
        "handoff",
        reason,
        None,
    )
    c = conv(psid)
    h = sql("SELECT * FROM handoffs WHERE conversation_id = :c AND status = 'open'", c=c.id).one()
    assert reason in h.reasons
    assert c.ownership == "human"
    assert (
        sql("SELECT count(*) FROM outbound_messages WHERE decision_id = :d", d=d.id).scalar() == 0
    )
    return d


# --- T02: language switch and ambiguity ----------------------------------------------------


def test_sinhala_then_english_link_request(catalog):
    say("ලින්ක් එක එවන්න")
    selected("T_SEND", "si")
    assert (conv().language, conv().language_reason) == ("si", "detected")
    say("send me the link")
    selected("T_SEND", "en")
    assert conv().language == "en"  # a clear switch is remembered at once (LANG-02)


def test_singlish_link_request(catalog, published):
    say("Link eka ewanna!")
    d = selected("T_SEND", "si-Latn")
    assert d.language_reason == "detected"
    outbound_id = sql("SELECT id FROM outbound_messages WHERE decision_id = :d", d=d.id).scalar()
    job_id = sql("SELECT id FROM jobs WHERE ref_id = :o AND kind = 'send'", o=outbound_id).scalar()
    assert (job_id, "send", 0) in published  # published after commit


def test_hari_after_the_offer(catalog):
    new_conversation(language="si-Latn", last_bot=catalog["T_OFFER"])
    say("hari")
    d = selected("T_SEND", "si-Latn")
    assert d.language_reason == "context"  # the affirmation reused the last clear language


def test_hari_as_the_first_message(catalog):
    say("hari")
    handed_off("NO_MATCH")


def test_hari_after_the_window(catalog):
    new_conversation(language="si-Latn", last_bot=catalog["T_OFFER"], minutes_ago=31)
    say("hari")
    handed_off("NO_MATCH")


def test_hari_after_another_message(catalog):
    new_conversation(language="si-Latn", last_bot=catalog["T_STEPS"])
    say("hari")
    handed_off("NO_MATCH")


# --- T04: media handoff --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("types", "reason"),
    [
        (("image",), "IMAGE"),
        (("audio",), "VOICE"),
        (("video",), "UNSUPPORTED_ATTACHMENT"),
        (("file",), "UNSUPPORTED_ATTACHMENT"),
        (("image", "file"), "UNSUPPORTED_ATTACHMENT"),
        (("fallback",), "UNSUPPORTED_ATTACHMENT"),  # shared content
    ],
)
def test_each_attachment_type_hands_off(catalog, types, reason):
    tap(wh.attachment("u1", types))
    handed_off(reason)
    assert conv().pending_attachment is False


def test_sticker_hands_off_as_image(catalog):
    item = wh.attachment("u1", ("image",))
    item["message"]["sticker_id"] = 369239263222822
    tap(item)
    handed_off("IMAGE")


def test_image_with_caption_is_an_attachment_case(catalog):
    tap(wh.attachment("u1", ("image",), "link eka ewanna"))
    handed_off("IMAGE")


def test_text_half_a_second_after_an_image(catalog):
    ts = wh.now_ms()
    post(wh.attachment("u1", ("image",), ts=ts))
    post(wh.text("u1", "link eka ewanna", ts=ts + 500))
    decide_all()
    [d] = decisions()  # the image's job was superseded by the text
    assert (d.status, d.handoff_reason) == ("handed_off", "IMAGE")
    assert sql("SELECT kind FROM events WHERE id = :e", e=d.trigger_event_id).scalar() == "text"


# --- T13: guided buttons -------------------------------------------------------------------


def test_button_payload_sends_its_message(catalog):
    tap(wh.postback("u1", "MENU:LANG:en", "English"))
    tap(wh.quick_reply("u1", "BTN:T_YES", "Yes"))
    selected("T_SEND", "en", path="payload")


def test_button_label_never_changes_the_language(catalog):
    say("link denna puluwanda")
    selected("T_OFFER", "si-Latn")
    tap(wh.quick_reply("u1", "BTN:T_YES", "Yes please send the link"))
    selected("T_SEND", "si-Latn", path="payload")
    assert conv().language == "si-Latn"


def test_unknown_payload(catalog):
    tap(wh.quick_reply("u1", "BTN:NOPE", "Yes"))
    handed_off("NO_MATCH")


def test_payload_of_a_disabled_message(catalog):
    with transaction() as session:
        versions.disable(session, catalog["T_OFFER"], None)  # its buttons leave the lookup
    tap(wh.postback("u1", "MENU:LANG:en", "English"))
    tap(wh.quick_reply("u1", "BTN:T_YES", "Yes"))
    handed_off("NO_MATCH")


def test_button_whose_target_is_disabled(catalog):
    with transaction() as session:
        versions.disable(session, catalog["T_SEND"], None)
    tap(wh.postback("u1", "MENU:LANG:en", "English"))
    tap(wh.quick_reply("u1", "BTN:T_YES", "Yes"))
    handed_off("MESSAGE_DISABLED")


def test_typed_button_label_is_routed_as_text(catalog):
    say("Ow")  # the Singlish label of T_YES, typed, not tapped: a bare affirmation
    handed_off("NO_MATCH")


def test_language_menu(catalog):
    tap(wh.postback("u1", "MENU:LANG:si", "සිංහල"))
    assert decisions() == []  # sends nothing
    assert (conv().language, conv().language_reason) == ("si", "menu")
    say("link")  # a product word only: the menu language is used
    assert selected("T_ANY", "si").language_reason == "menu"


def test_unknown_language_menu_code(catalog):
    tap(wh.postback("u1", "MENU:LANG:fr", "Français"))
    handed_off("NO_MATCH")


def test_menu_human(catalog):
    tap(wh.postback("u1", "MENU:HUMAN", "Talk to a person"))
    handed_off("HUMAN_REQUESTED")


def test_get_started_without_a_start_message(catalog):
    tap(wh.postback("u1", "GET_STARTED", "Get Started"))
    handed_off("NO_MATCH")


def test_get_started_with_a_start_message(catalog):
    sql("UPDATE pages SET start_message_key = 'T_OFFER' WHERE id = :p", p=flow.PAGE)
    tap(wh.postback("u1", "GET_STARTED", "Get Started", mid=False))
    d = selected("T_OFFER", "en", path="payload")
    assert d.language_reason == "button"
    assert conv().language is None  # a tapped label is never remembered


def test_get_started_with_a_disabled_start_message(catalog):
    sql("UPDATE pages SET start_message_key = 'T_OFFER' WHERE id = :p", p=flow.PAGE)
    with transaction() as session:
        versions.disable(session, catalog["T_OFFER"], None)
    tap(wh.postback("u1", "GET_STARTED", "Get Started"))
    handed_off("MESSAGE_DISABLED")


def test_language_menu_works_while_paused(catalog):
    sql("INSERT INTO automation_blockers (kind, details) VALUES ('MANUAL_PAUSE', 'test')")
    tap(wh.postback("u1", "MENU:LANG:si-Latn", "Singlish"))
    assert decisions() == []
    assert (conv().language, conv().language_reason, conv().ownership) == (
        "si-Latn",
        "menu",
        "bot",
    )


def test_language_menu_in_a_human_conversation_is_stored(catalog):
    post(wh.staff_echo("u1", "staff here"))
    tap(wh.postback("u1", "MENU:LANG:en", "English"))
    assert (conv().language, conv().ownership) == ("en", "human")


# --- other rules ---------------------------------------------------------------------------


def test_sensitive_topic_and_human_request(catalog):
    sql(
        "INSERT INTO sensitive_terms (normalized_term, topic) VALUES "
        "('zz refund', 'refund'), ('zz person', 'human')"
    )
    say("I want a zz refund")
    handed_off("SENSITIVE_TOPIC")
    say("let me talk to a zz person", psid="u2")
    handed_off("HUMAN_REQUESTED", psid="u2")


def test_message_without_the_language_variant(catalog):
    new_conversation(language="si")
    say("steps")  # T_STEPS has English only
    handed_off("NO_VARIANT")


def test_no_language_for_a_selected_message(catalog):
    say("link")  # a product word only, and no remembered language
    handed_off("LANGUAGE_UNCLEAR")


def test_the_pages_default_language_answers_an_unclear_first_message(catalog):
    sql("UPDATE pages SET default_language = 'en' WHERE id = :p", p=PAGE)
    say("link")  # no clear language and none remembered (§29.6)
    d = selected("T_ANY", "en")
    assert d.language_reason == "default"
    assert conv().language is None  # the default is for this turn only


def test_a_default_the_page_no_longer_uses_is_ignored(catalog):
    sql("UPDATE pages SET default_language = 'ta' WHERE id = :p", p=PAGE)
    say("link")
    handed_off("LANGUAGE_UNCLEAR")


def test_a_remembered_language_wins_over_the_default(catalog):
    sql("UPDATE pages SET default_language = 'en' WHERE id = :p", p=PAGE)
    new_conversation(language="si")
    say("link")
    assert selected("T_ANY", "si").language_reason == "context"


def test_ambiguous_trigger(catalog):
    # The editor prevents this; the runtime is defensive anyway (design §9.3).
    sql(
        "INSERT INTO message_triggers (normalized_phrase, message_id) VALUES ('zz both', :a), "
        "('zz both', :b)",
        a=catalog["T_SEND"],
        b=catalog["T_STEPS"],
    )
    new_conversation(language="en")
    say("zz both")
    handed_off("NO_MATCH")


def test_model_needed_goes_to_staff_until_s12(catalog):
    say("oya kohomada")
    handed_off("NO_MATCH")


# --- phase A gates -------------------------------------------------------------------------


def test_three_quick_fragments_give_one_decision(catalog):
    ts = wh.now_ms()
    post(wh.text("u1", "ane", ts=ts), wh.text("u1", "eka", ts=ts + 300))
    post(wh.text("u1", "link eka ewanna", ts=ts + 600))
    decide_all()
    [d] = decisions()
    assert (d.status, d.revision, d.message_key) == ("selected", 3, "T_SEND")
    statuses = sql(
        "SELECT j.status FROM jobs j JOIN conversations c ON c.id = j.conversation_id "
        "WHERE c.page_id = :p AND j.kind = 'decide'",
        p=PAGE,
    ).scalars()
    assert list(statuses) == ["done", "done", "done"]


def test_event_older_than_the_deadline(catalog):
    say("link eka ewanna", ts=wh.now_ms() - 6 * 60 * 1000)
    handed_off("STALE_MESSAGE")


def test_bad_deadline_setting_uses_the_default(catalog):
    sql("UPDATE settings SET value = '\"five minutes\"' WHERE key = 'reply_deadline_seconds'")
    try:
        say("link eka ewanna")
    finally:
        sql("UPDATE settings SET value = '300' WHERE key = 'reply_deadline_seconds'")
    selected("T_SEND", "si-Latn")


def test_deadline_comes_from_settings(catalog):
    sql("UPDATE settings SET value = '30' WHERE key = 'reply_deadline_seconds'")
    try:
        say("link eka ewanna", ts=wh.now_ms() - 60 * 1000)
    finally:
        sql("UPDATE settings SET value = '300' WHERE key = 'reply_deadline_seconds'")
    handed_off("STALE_MESSAGE")


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("MANUAL_PAUSE", "MANUAL_PAUSE"),
        ("BUDGET", "BUDGET_PAUSED"),
        ("NO_CAP", "BUDGET_PAUSED"),
        ("LEDGER_DRIFT", "BUDGET_PAUSED"),
        ("META_AUTH", "MANUAL_PAUSE"),
        ("RESTORED", "MANUAL_PAUSE"),
    ],
)
def test_active_blocker(catalog, kind, reason):
    sql("INSERT INTO automation_blockers (kind, details) VALUES (:k, 'test')", k=kind)
    say("link eka ewanna")
    handed_off(reason)


def test_attachment_comes_before_blockers(catalog):
    sql("INSERT INTO automation_blockers (kind, details) VALUES ('MANUAL_PAUSE', 'test')")
    tap(wh.attachment("u1", ("audio",)))
    handed_off("VOICE")


def test_human_owned_conversation_gets_no_decision(catalog):
    post(wh.staff_echo("u1", "staff here"))
    say("link eka ewanna")
    assert decisions() == []


def test_turns_before_resume_are_ignored(catalog):
    ts = wh.now_ms()
    post(wh.text("u1", "hi", ts=ts))
    sql(
        "UPDATE conversations SET bot_resume_after = to_timestamp(:t / 1000.0) WHERE psid = 'u1'",
        t=ts + 1000,
    )
    decide_all()
    assert decisions() == []
    say("link eka ewanna", ts=ts + 2000)
    selected("T_SEND", "si-Latn")


def test_busy_conversation_waits_without_using_an_attempt(catalog):
    post(wh.text("u1", "link eka ewanna"))
    sql("UPDATE jobs SET due_at = now() WHERE kind = 'decide'")
    job_id = sql("SELECT id FROM jobs WHERE kind = 'decide'").scalar()
    with transaction() as holder:
        assert conversation_lock(holder, conv().id)
        tasks.run_job(job_id)
    job = sql("SELECT * FROM jobs WHERE id = :j", j=job_id).one()
    assert (job.status, job.attempts) == ("pending", 0)
    assert decisions() == []
    decide_all()
    selected("T_SEND", "si-Latn")


def test_the_decision_runs_under_the_conversation_lock(catalog, monkeypatch):
    post(wh.text("u1", "link eka ewanna"))
    real = decide_module.decide
    entered, release = threading.Event(), threading.Event()

    def slow(session, event_id):
        entered.set()
        release.wait(5)
        return real(session, event_id)

    monkeypatch.setattr(decide_module, "decide", slow)
    sql("UPDATE jobs SET due_at = now() WHERE kind = 'decide'")
    job_id = sql("SELECT id FROM jobs WHERE kind = 'decide'").scalar()
    worker = threading.Thread(target=tasks.run_job, args=(job_id,))
    worker.start()
    try:
        assert entered.wait(5)
        with transaction() as other:
            assert not conversation_lock(other, conv().id)
    finally:
        release.set()
        worker.join(5)
    selected("T_SEND", "si-Latn")


def test_a_decided_turn_is_not_decided_twice(catalog):
    say("link eka ewanna")
    event_id = decisions()[-1].trigger_event_id
    with transaction() as session:
        assert conversation_lock(session, conv().id)
        assert decide_module.decide(session, event_id) == "already_decided"
        assert decide_module.decide(session, -1) == "missing"
    assert len(decisions()) == 1


# --- find_trigger --------------------------------------------------------------------------


def lookup(catalog, phrase, language=None, last_bot=None, sent_minutes_before=None):
    at = sql("SELECT now()").scalar()
    sent = None if sent_minutes_before is None else at - timedelta(minutes=sent_minutes_before)
    conv_ = SimpleNamespace(last_bot_message_id=last_bot, last_bot_sent_at=sent)
    with transaction() as session:
        return find_trigger(session, flow.PAGE, phrase, language, conv_, at)


def test_find_trigger_language(catalog):
    assert lookup(catalog, "link eka ewanna", "si-Latn") == catalog["T_SEND"]
    assert lookup(catalog, "link eka ewanna", "en") is None  # language-specific
    assert lookup(catalog, "link eka ewanna", None) is None
    assert lookup(catalog, "steps", None) == catalog["T_STEPS"]  # any language
    assert lookup(catalog, "steps", "si") == catalog["T_STEPS"]
    assert lookup(catalog, "", "en") is None
    assert lookup(catalog, "nothing here", "en") is None


def test_find_trigger_context_window(catalog):
    offer = catalog["T_OFFER"]
    assert lookup(catalog, "hari", "si", offer, 29.9) == catalog["T_SEND"]
    assert lookup(catalog, "hari", "si", offer, 30) == catalog["T_SEND"]
    assert lookup(catalog, "hari", "si", offer, 30.1) is None
    assert lookup(catalog, "hari", "si", offer, -1) is None  # sent after the customer wrote
    assert lookup(catalog, "hari", "si", catalog["T_STEPS"], 1) is None
    assert lookup(catalog, "hari", "si", offer, None) is None  # never sent
    assert lookup(catalog, "hari", "si") is None


def test_find_trigger_ambiguity(catalog):
    sql(
        "INSERT INTO message_triggers (normalized_phrase, message_id) VALUES ('zz two', :a), "
        "('zz two', :b)",
        a=catalog["T_SEND"],
        b=catalog["T_STEPS"],
    )
    assert lookup(catalog, "zz two") == AMBIGUOUS


# --- Browser Pages: a typed list number or button words is a tap (plan §5.3) ---------------


@pytest.fixture
def offer_sent(catalog, monkeypatch):
    """T_OFFER went out to u1 as a browser Page reply, with its button as a numbered list."""
    monkeypatch.setattr(decide_module, "is_fbweb_page", lambda page_id: True)
    say("link denna puluwanda")
    d = selected("T_OFFER", "si-Latn")
    sql(
        "UPDATE outbound_messages SET status = 'sent', message_version_id = "
        "(SELECT current_version_id FROM messages WHERE id = :m), quick_replies = "
        "CAST(:q AS jsonb) WHERE decision_id = :d",
        m=catalog["T_OFFER"], d=d.id,
        q='[{"content_type": "text", "title": "Ow", "payload": "BTN:T_YES"}]',
    )  # fmt: skip
    sql(
        "UPDATE conversations SET last_bot_message_id = :m, last_bot_sent_at = now() "
        "WHERE page_id = :p AND psid = 'u1'",
        m=catalog["T_OFFER"], p=PAGE,
    )  # fmt: skip


@pytest.mark.parametrize("typed", ["1", "1.", " 1 ", "Ow", "yes", "ඔව්"])
def test_browser_page_typed_tap(offer_sent, typed):
    say(typed)
    selected("T_SEND", "si-Latn", path="payload")


@pytest.mark.parametrize("typed", ["2", "0", "Ow please", "²", "①", "😡", "???"])
def test_browser_page_other_text_is_text(offer_sent, typed):
    say(typed)
    assert decisions("u1")[-1].path != "payload"


def test_typed_number_on_a_messenger_page_is_text(catalog):
    say("link denna puluwanda")
    say("1")
    assert decisions("u1")[-1].path != "payload"
