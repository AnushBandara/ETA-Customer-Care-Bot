"""The AI language detector through the fake AI Gateway (plan S27, design §29, T22).

Each test drives the real flow: signed webhook, then the decide job. MODE is rules_only, so
the only AI call is the detector's; the decision records the turn's language either way.
"""

import json

import pytest
from pydantic import SecretStr

from app.config import get_settings
from app.db.session import transaction
from app.evaluation import detect_eval
from app.jobs import tasks
from app.routing import detect
from tests.support import flow
from tests.support import webhook as wh
from tests.support.flow import PAGE, conv, decisions, post, sql

PSID = "psid-private-27"
NAME = "Kumudini"
UNCLEAR = "qwrt zxcv"  # the word lists cannot tell
SINGLISH = "mata app eka download karanna one"  # the word lists are sure


@pytest.fixture(autouse=True)
def live(monkeypatch, fake_gateway):
    monkeypatch.setattr(tasks, "publish", lambda *args: True)
    settings = get_settings()
    values = {
        "mode": "rules_only", "detect_model": "test-detect", "detect_api": "chat",
        "detect_price_version": "test-det-v1", "ai_gateway_base_url": f"{fake_gateway.url}/v1",
        "ai_gateway_key_live": SecretStr("live-key"), "ai_gateway_key_eval": SecretStr("eval-key"),
    }  # fmt: skip
    for name, value in values.items():
        monkeypatch.setattr(settings, name, value)
    last_run = sql("SELECT coalesce(max(id), 0) FROM eval.runs").scalar()
    with flow.cleaned():
        sql("INSERT INTO model_prices VALUES ('test-det-v1', 'test-detect', 100000, 400000, "
            "now())")  # fmt: skip
        sql("UPDATE pages SET language_detector = 'ai_unsure' WHERE id = :p", p=PAGE)
        try:
            yield fake_gateway
        finally:
            sql("DELETE FROM eval.results WHERE run_id > :r", r=last_run)
            sql("DELETE FROM eval.runs WHERE id > :r", r=last_run)
            sql("DELETE FROM eval.cases WHERE thread_id LIKE 'det%'")


def detector(name: str) -> None:
    sql("UPDATE pages SET language_detector = :d WHERE id = :p", d=name, p=PAGE)


def say(text: str, psid: str = PSID) -> None:
    post(wh.text(psid, text))
    flow.run_jobs("decide")


def calls(gateway) -> list[dict]:
    return gateway.calls("/chat/completions")


def event():
    return sql(
        "SELECT e.id, e.ai_language, e.ai_language_status FROM events e JOIN conversations c "
        "ON c.id = e.conversation_id WHERE c.psid = :u AND e.direction = 'in' "
        "ORDER BY e.id DESC LIMIT 1", u=PSID,
    ).one()  # fmt: skip


def detect_attempts():
    return sql(
        "SELECT event_id, state, outcome, cost_micro, decision_id FROM model_attempts "
        "WHERE task = 'detect' ORDER BY id"
    ).all()


def test_word_lists_never_ask(live):
    detector("words")
    say(UNCLEAR)
    assert calls(live) == []
    d = decisions(PSID)[-1]
    assert (d.language, d.language_reason) == (None, "unclear")
    assert event().ai_language_status is None


def test_an_unsure_turn_asks_and_the_ai_language_is_used(live):
    live.script({"language": "si-Latn", "cost": 0.000015})
    post(wh.text(PSID, "hello"))
    sql("UPDATE conversations SET first_name = :n WHERE psid = :p", n=NAME, p=PSID)
    sql("UPDATE jobs SET status = 'done' WHERE kind = 'decide'")
    say(f"{UNCLEAR} {NAME} 0771234567")
    (call,) = calls(live)
    sent = json.loads(call["body"]["messages"][1]["content"])["text"]
    assert NAME not in json.dumps(call["body"]) and "0771234567" not in sent
    assert call["headers"]["authorization"] == "Bearer live-key"
    enum = call["body"]["response_format"]["json_schema"]["schema"]["properties"]["language"]
    assert enum["enum"] == ["si", "si-Latn", "en", "unknown"]  # the Page's languages only
    d = decisions(PSID)[-1]
    assert (d.language, d.language_reason) == ("si-Latn", "ai")
    assert conv(PSID).language == "si-Latn"  # remembered like a clear turn
    e = event()
    assert (e.ai_language, e.ai_language_status) == ("si-Latn", "ok")
    assert detect_attempts() == [(e.id, "settled", "detected", 15, None)]


def test_a_sure_turn_does_not_ask_when_unsure_only(live):
    say(SINGLISH)
    assert calls(live) == []
    assert decisions(PSID)[-1].language_reason == "detected"


def test_every_message_asks_and_the_ai_wins(live):
    detector("ai_always")
    live.script({"language": "en"})
    say(SINGLISH)
    assert len(calls(live)) == 1
    d = decisions(PSID)[-1]
    assert (d.language, d.language_reason) == ("en", "ai")


@pytest.mark.parametrize(
    ("step", "status"),
    [({"language": "unknown"}, "unknown"), ({"status": 500}, "rejected"),
     ({"content": "not json"}, "invalid")],
)  # fmt: skip
def test_failures_fall_back_to_the_word_lists(live, step, status):
    live.script(step)
    say(UNCLEAR)
    d = decisions(PSID)[-1]
    assert (d.language, d.language_reason) == (None, "unclear")
    assert (event().ai_language, event().ai_language_status) == (None, status)


def test_a_slow_answer_falls_back(live, monkeypatch):
    monkeypatch.setattr(detect, "TIMEOUT", 0.3)
    live.script({"timeout": True})
    say(UNCLEAR)
    assert decisions(PSID)[-1].language_reason == "unclear"
    assert event().ai_language_status == "timeout"
    assert detect_attempts()[0].state == "uncertain"  # billing unknown (BUD-04)


def test_no_budget_means_no_request(live):
    sql("UPDATE budget_periods SET cap_micro = 1 WHERE page_id = :p", p=PAGE)
    say(UNCLEAR)
    assert calls(live) == []
    assert event().ai_language_status == "no_budget"


def test_the_detection_cost_counts_toward_the_page(live):
    live.script({"language": "en", "cost": 0.00002})
    say(UNCLEAR)
    settled = sql("SELECT settled_micro, reserved_micro FROM budget_periods WHERE page_id = :p "
                  "AND period_end > now()", p=PAGE).one()  # fmt: skip
    assert (settled.settled_micro, settled.reserved_micro) == (20, 0)


def test_a_retried_job_asks_once(live, monkeypatch):
    """The worker dies after the call is admitted: the retry never asks again, and the
    reservation becomes uncertain instead of staying held."""
    real, crashed = detect.detect_language, []

    def dies_once(*args):
        if not crashed:
            crashed.append(1)
            raise RuntimeError("worker died")
        return real(*args)

    monkeypatch.setattr(detect, "detect_language", dies_once)
    post(wh.text(PSID, UNCLEAR))
    for _ in range(3):
        flow.run_jobs("decide")
    assert calls(live) == []  # the crash happened before the request; no second try
    assert event().ai_language_status == "timeout"
    assert [(a.state, a.outcome) for a in detect_attempts()] == [("uncertain", "timeout")]
    assert decisions(PSID)[-1].language_reason == "unclear"
    assert detect.ask(event().id) == "asked"


def test_turns_that_go_to_staff_anyway_never_ask(live):
    """A sensitive topic, a stale turn, or a pending attachment hands off whatever the
    language: nothing is sent out or paid for."""
    sql("INSERT INTO sensitive_terms (normalized_term, topic) VALUES ('zz qwrt', 'payment')")
    say("zz qwrt zxcv")
    assert decisions(PSID)[-1].handoff_reason == "SENSITIVE_TOPIC"
    old = wh.now_ms() - 3_600_000
    post(wh.text("psid-stale", "zzz qqq", ts=old))
    flow.run_jobs("decide")
    assert decisions("psid-stale")[-1].handoff_reason == "STALE_MESSAGE"
    assert calls(live) == []
    assert sql("SELECT count(*) FROM model_attempts WHERE task = 'detect'").scalar() == 0


def test_buttons_menu_taps_and_attachments_never_ask(live):
    detector("ai_always")
    post(wh.postback(PSID, "GET_STARTED"))
    post(wh.quick_reply(PSID, "MENU:LANG:en"))
    post(wh.attachment(PSID, "image"))
    flow.run_jobs("decide")
    assert calls(live) == []


def test_a_menu_choice_wins(live):
    detector("ai_always")
    post(wh.text(PSID, "hello"))
    sql("UPDATE conversations SET language = 'en', language_reason = 'menu' WHERE psid = :p",
        p=PSID)  # fmt: skip
    sql("UPDATE jobs SET status = 'done' WHERE kind = 'decide'")
    say(UNCLEAR)
    assert calls(live) == []
    d = decisions(PSID)[-1]
    assert (d.language, d.language_reason) == ("en", "menu")


def test_a_menu_choice_made_after_the_call_still_wins(live):
    """The AI answered before the lock, but the customer tapped the menu in between."""
    live.script({"language": "si-Latn"})
    post(wh.text(PSID, UNCLEAR))
    detect.ask(event().id)
    sql("UPDATE conversations SET language = 'en', language_reason = 'menu' WHERE psid = :p",
        p=PSID)  # fmt: skip
    flow.run_jobs("decide")
    assert len(calls(live)) == 1  # phase 0 already asked; the job does not ask again
    d = decisions(PSID)[-1]
    assert (d.language, d.language_reason) == ("en", "menu")


def test_detect_eval_every_message_counts_disagreements_with_sure_words(live):
    add_case("det-s", SINGLISH, "si-Latn")
    live.script({"language": "en"})
    run_id = detect_eval.run("ai_always", page_id=PAGE)
    with transaction() as session:
        n = detect_eval.summary(session, run_id)["all"]
    assert (n["sure_asked"], n["sure_disagreed"], n["right"]) == (1, 1, 0)


def test_an_ai_language_the_page_does_not_use_is_ignored(live):
    live.script({"language": "en"})
    post(wh.text(PSID, UNCLEAR))
    detect.ask(event().id)
    sql("UPDATE pages SET languages = '{si,si-Latn}' WHERE id = :p", p=PAGE)
    flow.run_jobs("decide")
    assert event().ai_language == "en"
    assert decisions(PSID)[-1].language_reason == "unclear"


def add_case(thread: str, text: str, reply: str | None) -> None:
    sql("INSERT INTO eval.cases (thread_id, turn_index, split, text, reply_language, source) "
        "VALUES (:t, 0, 'tune', :x, :r, 'synthetic')", t=thread, x=text, r=reply)  # fmt: skip


def test_detect_eval_scores_against_the_staff_reply_language(live):
    cases = [("si-Latn", UNCLEAR), ("si-Latn", SINGLISH), ("en", "zzz qqq"), (None, "hari")]
    for i, (reply, text) in enumerate(cases):
        add_case(f"det{i}", text, reply)
    words = detect_eval.run("words", page_id=PAGE)
    # Calls run in parallel, so both unclear turns get the same answer: one right, one wrong.
    live.script({"language": "si-Latn", "cost": 0.00001}, {"language": "si-Latn", "cost": 0.00001})
    unsure = detect_eval.run("ai_unsure", page_id=PAGE)
    assert len(calls(live)) == 2  # the two unclear turns; the clear one and "hari" do not ask
    with transaction() as session:
        w = detect_eval.summary(session, words)["all"]
        u = detect_eval.summary(session, unsure)
        latest = detect_eval.latest(session, PAGE)
    assert (w["cases"], w["scored"], w["right"], w["asked"]) == (4, 3, 1, 0)
    assert (u["all"]["scored"], u["all"]["right"], u["all"]["asked"], u["all"]["failed"]) == (
        3, 2, 2, 0)  # fmt: skip
    assert u["all"]["cost_micro"] == 20 and u["si-Latn"]["right"] == 2
    assert (u["all"]["sure_asked"], u["all"]["unsure_asked"], u["all"]["unsure_named"]) == (0, 2, 2)
    assert u["en"]["right"] == 0
    assert set(latest) == {"words", "ai_unsure"} and latest["ai_unsure"]["model"] == "test-detect"
    assert "right/scored" in detect_eval.report([words, unsure])
    assert sql("SELECT count(*) FROM model_attempts WHERE task = 'detect'").scalar() == 0
