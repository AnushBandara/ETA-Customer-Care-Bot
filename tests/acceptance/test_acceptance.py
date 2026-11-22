"""Acceptance tests T01-T16 against the running stack (requirements §11, design §21.2).
T17 (queue resilience) is scripts/chaos.sh. Scenarios already tested in detail in-process
are checked here once, end to end, through real workers, Redis, and the fakes.
"""

import subprocess
import time

import httpx

from app.db.session import transaction
from app.messages import versions
from tests.acceptance.conftest import (
    DASHBOARD,
    GATEWAY,
    META,
    WEBHOOK,
    decisions,
    post,
    sends,
    settle,
    texts,
    wait,
)  # fmt: skip
from tests.support import webhook as wh
from tests.support.flow import conv, open_handoff_reasons, outbound, sql


def say(psid: str, text: str, **kwargs) -> None:
    assert post(wh.text(psid, text, **kwargs)).status_code == 200
    settle()


def last_reason(psid: str) -> str | None:
    return decisions(psid)[-1].handoff_reason


# --- T01 webhook security and batch retry -------------------------------------------------


def test_t01_bad_signatures_store_nothing_and_a_retried_batch_sends_once():
    bad = wh.text("acc-t01", "plain please", mid="m_acc_bad")
    assert post(bad, secret="wrong").status_code == 401
    assert sql("SELECT count(*) FROM events WHERE source_key LIKE 'm_acc%'").scalar() == 0
    item = wh.text("acc-t01", "plain please", mid="m_acc_t01")
    assert post(item, item).status_code == 200  # a duplicate inside the batch
    assert post(item).status_code == 200  # Meta retries the batch
    settle()
    assert texts("acc-t01") == ["Here it is"]  # "plain please" is English


# --- T02 language switch --------------------------------------------------------------------


def test_t02_each_reply_uses_the_language_of_the_turn():
    say("acc-t02", "link eka ewanna")
    say("acc-t02", "send the link please")
    assert texts("acc-t02") == ["Hari, link eka", "Hi, here"]


# --- T03 predefined only --------------------------------------------------------------------


def test_t03_the_model_only_chooses_from_the_list():
    answer = {"language": "en", "suitability": "high"}
    GATEWAY.script({**answer, "choice": "T_MODEL"}, {**answer, "choice": "T_NOT_A_MESSAGE"})
    say("acc-t03", "how do I begin with this game please")
    assert texts("acc-t03") == ["Start like this"], decisions("acc-t03")
    say("acc-t03b", "how do I begin with this game please")
    assert texts("acc-t03b") == [] and open_handoff_reasons("acc-t03b"), decisions("acc-t03b")


# --- T04 media --------------------------------------------------------------------------------


def test_t04_media_goes_to_staff_and_cancels_a_text_reply():
    assert post(wh.attachment("acc-t04", "image")).status_code == 200
    settle()
    assert open_handoff_reasons("acc-t04") and texts("acc-t04") == []
    post(wh.attachment("acc-t04b", "image"), wh.text("acc-t04b", "plain please"))
    settle()
    assert texts("acc-t04b") == []


# --- T05 silent human ownership ---------------------------------------------------------------


def test_t05_a_handoff_sends_nothing_and_staff_own_the_conversation():
    say("acc-t05", "mata refund ekak one")
    assert texts("acc-t05") == [] and conv("acc-t05").ownership == "human"
    assert last_reason("acc-t05") == "SENSITIVE_TOPIC"  # labels: not mapped on the test Page
    say("acc-t05", "plain please")  # later turns stay with staff
    assert texts("acc-t05") == []


# --- T06 ad referrals -----------------------------------------------------------------------


def test_t06_the_ad_is_recorded():
    post(wh.referral("acc-t06", ad_id="300000000000099"), wh.text("acc-t06", "plain please"))
    settle()
    assert conv("acc-t06").first_referral["ad_id"] == "300000000000099"
    assert texts("acc-t06") == ["Here it is"]


# --- T07 budget boundary ---------------------------------------------------------------------


def test_t07_no_budget_stops_even_rule_replies():
    sql(
        "UPDATE budget_periods SET cap_micro = 0 WHERE period_start <= now() AND period_end > now()"
    )
    say("acc-t07", "plain please")
    assert texts("acc-t07") == [] and last_reason("acc-t07") in ("BUDGET_PAUSED", "NO_CAP")


# --- T08 billing errors ---------------------------------------------------------------------


def test_t08_a_gateway_budget_rejection_pauses_automation():
    GATEWAY.script({"status": 402})
    say("acc-t08", "how do I begin with this game please")
    kinds = sql("SELECT kind FROM automation_blockers WHERE resolved_at IS NULL").scalars().all()
    assert "BUDGET" in kinds
    say("acc-t08b", "plain please")  # every later turn waits for an admin
    assert texts("acc-t08b") == []


# --- T09 stale work -----------------------------------------------------------------------


def test_t09_an_old_turn_is_never_sent():
    old = wh.now_ms() - 6 * 60 * 1000
    say("acc-t09", "plain please", ts=old)
    assert texts("acc-t09") == [] and last_reason("acc-t09") == "STALE_MESSAGE"


# --- T10 deployment ---------------------------------------------------------------------------


def test_t10_services_answer_and_only_the_webhook_route_exists():
    assert httpx.get(f"{DASHBOARD}/healthz").json() == {"database": "ok", "migrations": "current"}
    base = WEBHOOK.rsplit("/webhooks", 1)[0]
    for path in ("/", "/docs", "/openapi.json", "/login", "/webhooks"):
        assert httpx.get(base + path).status_code == 404, path
    fresh = sql("SELECT component || ':' || instance FROM heartbeats "
                "WHERE at > now() - interval '1 minute'").scalars().all()  # fmt: skip
    assert {"worker:fast@worker-fast", "worker:bg@worker-bg", "beat:beat"} <= set(fresh)


# --- T13 buttons ----------------------------------------------------------------------------


def test_t13_a_button_sends_its_message():
    say("acc-t13", "link eka ewanna")  # the button's message, in Singlish
    assert post(wh.quick_reply("acc-t13", "BTN:T_MORE", "Thawa")).status_code == 200
    settle()
    assert texts("acc-t13") == ["Hari, link eka", "Menna"]
    post(wh.quick_reply("acc-t13b", "BTN:T_UNKNOWN", "?"))
    settle()
    assert texts("acc-t13b") == [] and last_reason("acc-t13b") == "NO_MATCH"


# --- T14 customer name ------------------------------------------------------------------------


def test_t14_the_name_from_the_profile_or_the_no_name_version():
    META.configure(profiles={"acc-t14": "Nimal"})
    say("acc-t14", "link eka ewanna")
    say("acc-t14b", "link eka ewanna")
    assert texts("acc-t14") == ["Hari Nimal, link eka"]
    assert texts("acc-t14b") == ["Hari, link eka"], (decisions("acc-t14b"), outbound("acc-t14b"))


# --- T15 message management -------------------------------------------------------------------


def test_t15_a_disabled_message_is_never_sent(stack):
    with transaction() as session:
        versions.disable(session, stack["T_PLAIN"], stack["user"])
    say("acc-t15", "plain please")
    assert texts("acc-t15") == [] and open_handoff_reasons("acc-t15")


# --- T16 review queue ---------------------------------------------------------------------


def test_t16_every_sent_reply_gets_one_review_item():
    say("acc-t16", "plain please")
    wait(lambda: outbound("acc-t16") and outbound("acc-t16").status == "sent", what="the send")
    reviews = sql("SELECT count(*) FROM review_items WHERE outbound_id = :o",
                  o=outbound("acc-t16").id).scalar()  # fmt: skip
    assert reviews == 1 and len(sends("acc-t16")) == 1


# --- T12 logs ---------------------------------------------------------------------------------


def test_t12_logs_hold_no_names_texts_psids_or_tokens():
    META.configure(profiles={"acc-t12-psid": "Kumudini"})
    say("acc-t12-psid", "link eka ewanna")
    time.sleep(1)
    logs = subprocess.run(  # noqa: S603
        ["docker", "compose", "-f", "docker-compose.test.yml", "--profile", "stack", "logs",  # noqa: S607
         "--no-color", "webhook", "worker-fast", "worker-bg", "beat", "dashboard"],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    assert logs, "no logs captured"
    secrets = ("Kumudini", "acc-t12-psid", "link eka ewanna", "Hari Kumudini", "test-page-token",
               "test-app-secret", "test-live-key", "test-telegram-token")  # fmt: skip
    for secret in secrets:
        assert secret not in logs, secret


# --- T18 several Pages, T19 an added language (design §26) ----------------------------------

P2 = "200000000000009"


def second_page() -> None:
    """Shop IN, with its own token and budget. The stack shares the test PAGE_TOKEN_KEY."""
    from app.meta.tokens import encrypt
    from tests.support import flow

    META.configure(tokens={"tok-two": {"id": P2, "name": "Shop IN"}})
    flow.add_page(P2, "Shop IN", token_encrypted=encrypt("tok-two"))
    plain = {
        "variants": {"en": {"text": "Hello from IN"}},
        "triggers": [{"phrase": "plain please"}],
    }
    flow.make_catalog({"T_PLAIN": plain}, page_id=P2)


def tokens(psid: str) -> list[str]:
    return [c["headers"]["authorization"].removeprefix("Bearer ") for c in sends(psid)]


def test_t18_each_page_answers_with_its_own_messages_token_and_budget():
    second_page()
    say("acc-t18", "plain please")  # the test Page
    say("acc-t18b", "plain please", page_id=P2)  # Shop IN, just added: heard at once
    settle()
    assert texts("acc-t18") == ["Here it is"] and tokens("acc-t18") == ["test-page-token"]
    assert texts("acc-t18b") == ["Hello from IN"] and tokens("acc-t18b") == ["tok-two"]
    # Shop IN's budget runs out: only Shop IN stops (BUD-08).
    sql("UPDATE budget_periods SET cap_micro = 0 WHERE page_id = :p", p=P2)
    say("acc-t18c", "plain please", page_id=P2)
    say("acc-t18d", "plain please")
    settle()
    assert texts("acc-t18c") == [] and texts("acc-t18d") == ["Here it is"]
    # An unknown Page saves nothing.
    say("acc-t18e", "plain please", page_id="999999")
    settle()
    assert sql("SELECT count(*) FROM conversations WHERE page_id = '999999'").scalar() == 0


def test_t19_an_added_language_is_recognized_and_its_variant_sent():
    from app import pages
    from tests.support import flow

    second_page()
    user = flow.flow_user()
    with transaction() as session:
        pages.add_language(session, "ta", "Tamil", "தமிழ்", "Taml", user)
        pages.update_page(
            session, P2, user, name="Shop IN", languages=["en", "ta"], model_languages=[],
            human_label="Talk to us", start_message_key=None,
        )  # fmt: skip
    flow.make_catalog({"T_TA": {"variants": {"ta": {"text": "வணக்கம்"}},
                                "triggers": [{"phrase": "வணக்கம்"}]}}, page_id=P2)  # fmt: skip
    say("acc-t19", "வணக்கம்", page_id=P2)
    say("acc-t19b", "எனக்கு உதவி வேண்டும் தயவுசெய்து", page_id=P2)  # Tamil, no rule: staff
    settle()
    assert texts("acc-t19") == ["வணக்கம்"]
    assert decisions_on(P2, "acc-t19")[-1].language == "ta"
    assert texts("acc-t19b") == [] and decisions_on(P2, "acc-t19b")[-1].handoff_reason == "NO_MATCH"


def decisions_on(page: str, psid: str):
    from tests.support import flow

    return flow.decisions(psid, page)


# --- T20 files in replies -----------------------------------------------------------------------


def test_t20_a_reply_sends_its_files_in_order_and_uploads_each_once():
    from app.messages import media
    from tests.support import flow

    user = flow.flow_user()
    with transaction() as session:
        jpg = media.store(session, "steps.jpg", b"\xff\xd8\xff\xe0" + b"j" * 64, user).id
        mp3 = media.store(session, "voice.mp3", b"ID3\x04" + b"a" * 64, user).id
    flow.make_catalog({"T_PIC": {
        "variants": {"en": {"text": "Watch this", "files": [jpg, mp3]}},
        "triggers": [{"phrase": "show me how"}],
        "buttons": [{"button_id": "T_PIC_MORE", "labels": {"en": "More"},
                     "target_key": "T_PLAIN"}],
    }})  # fmt: skip
    # Enabling the message uploads its files on worker-bg before any reply needs them.
    wait(lambda: len(META.state()["uploads"]) == 2, what="the warm-up uploads")
    say("acc-t20", "show me how")
    say("acc-t20b", "show me how")
    settle()
    for psid in ("acc-t20", "acc-t20b"):
        sent = [c["body"]["message"] for c in sends(psid)]
        assert [m.get("text") or m["attachment"]["type"] for m in sent] == [
            "Watch this", "image", "audio",
        ]  # fmt: skip
        assert ["quick_replies" in m for m in sent] == [False, False, True]
        assert outbound(psid).status == "sent" and outbound(psid).parts_sent == 3
    assert len(META.state()["uploads"]) == 2  # each file once, then reused
    # A page renamed as a picture can never be stored.
    with transaction() as session:
        try:
            media.store(session, "evil.jpg", b"<html><script>", user)
        except media.BadFile:
            pass
        else:
            raise AssertionError("a non-media file was stored")


# --- T21 translate first ------------------------------------------------------------------------


def test_t21_a_translated_turn_is_chosen_from_english_and_answered_as_before():
    from tests.support.flow import PAGE

    sql("INSERT INTO model_prices VALUES ('test-tr-v1', 'test-translate', 100000, 400000, now()) "
        "ON CONFLICT DO NOTHING")  # fmt: skip
    sql("UPDATE pages SET translate_languages = '{en}' WHERE id = :p", p=PAGE)
    answer = {"language": "en", "suitability": "high", "choice": "T_MODEL"}
    GATEWAY.script({}, answer)  # the translation, then the choice
    say("acc-t21", "how do I begin with this game please")
    assert texts("acc-t21") == ["Start like this"], decisions("acc-t21")
    d = decisions("acc-t21")[-1]
    assert (d.translation_status, d.translation) == (
        "ok", "EN: how do I begin with this game please",
    )  # fmt: skip
    tasks = sql("SELECT task FROM model_attempts WHERE decision_id = :d ORDER BY id",
                d=d.id).scalars().all()  # fmt: skip
    assert tasks == ["select", "translate"]
    say("acc-t21b", "plain please")  # a rule: no translation
    assert texts("acc-t21b") == ["Here it is"]
    assert decisions("acc-t21b")[-1].translation_status is None


# --- T22 language detector ----------------------------------------------------------------------


def test_t22_an_unsure_turn_asks_the_ai_detector_and_a_sure_one_does_not():
    from tests.support.flow import PAGE

    sql("INSERT INTO model_prices VALUES ('test-det-v1', 'test-detect', 100000, 400000, now()) "
        "ON CONFLICT DO NOTHING")  # fmt: skip
    sql("UPDATE pages SET language_detector = 'ai_unsure' WHERE id = :p", p=PAGE)
    GATEWAY.script({"language": "en", "cost": 0.00001})  # the detector; the rest default
    say("acc-t22", "qwrt zxcv")
    d = decisions("acc-t22")[-1]
    assert (d.language, d.language_reason) == ("en", "ai")
    detections = "SELECT count(*) FROM model_attempts WHERE task = 'detect'"
    assert sql(detections).scalar() == 1
    body = GATEWAY.calls("/chat/completions")[0]["body"]
    assert body["response_format"]["json_schema"]["name"] == "language"
    say("acc-t22b", "mata app eka download karanna one")  # sure: Singlish
    assert decisions("acc-t22b")[-1].language_reason == "detected"
    assert sql(detections).scalar() == 1  # no second detection
