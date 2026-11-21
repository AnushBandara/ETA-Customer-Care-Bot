"""Translate first through the fake AI Gateway (plan S26, design §28, T21).

Each test drives the real flow: signed webhook, then the decide job, MODE=live. The
selection model and the translation model both use the chat API here, so a translated turn
makes two calls in order: translate, then select. Script the selection as the second step.
"""

import json

import pytest
from pydantic import SecretStr

from app.config import get_settings
from app.db.session import transaction
from app.evaluation import labels, run_eval
from app.jobs import tasks
from app.ops import purge
from app.routing import translate
from tests.support import flow
from tests.support import webhook as wh
from tests.support.flow import PAGE, conv, decisions, open_handoff_reasons, outbound, post, sql

PSID = "psid-private-8"
NAME = "Kumudini"
LINK_TEXT = "mata app eka download karanna one"  # Singlish, no rule matches
PICK_LINK = {"language": "si-Latn", "choice": "T_LINK", "suitability": "high"}
SPECS = {
    "T_LINK": {
        "model_available": True,
        "description": "Sends the app download link when the customer asks how to get the app.",
        "variants": {
            "si-Latn": {"text": "Menna https://get.test/app"},
            "en": {"text": "Here it is https://get.test/app"},
        },
    },  # fmt: skip
    "T_PLAIN": {
        "variants": {"si-Latn": {"text": "Menna"}, "en": {"text": "Here"}},
        "triggers": [{"phrase": "plain please"}],
    },
}


@pytest.fixture(autouse=True)
def live(monkeypatch, fake_gateway):
    monkeypatch.setattr(tasks, "publish", lambda *args: True)
    settings = get_settings()
    values = {
        "mode": "live", "ai_model": "test-model", "ai_price_version": "test-v1", "ai_api": "chat",
        "translate_model": "test-translate", "translate_price_version": "test-tr-v1",
        "ai_gateway_base_url": f"{fake_gateway.url}/v1",
        "ai_gateway_key_live": SecretStr("live-key"), "ai_gateway_key_eval": SecretStr("eval-key"),
    }  # fmt: skip
    for name, value in values.items():
        monkeypatch.setattr(settings, name, value)
    last_run = sql("SELECT coalesce(max(id), 0) FROM eval.runs").scalar()
    with flow.cleaned():
        sql("INSERT INTO model_prices VALUES ('test-v1', 'test-model', 1000000, 4000000, now())")
        sql("INSERT INTO model_prices VALUES ('test-tr-v1', 'test-translate', 100000, 400000, "
            "now())")  # fmt: skip
        sql("UPDATE pages SET model_languages = '{si-Latn,en}', "
            "translate_languages = '{si-Latn}' WHERE id = :p", p=PAGE)  # fmt: skip
        try:
            yield fake_gateway
        finally:
            sql("DELETE FROM eval.results WHERE run_id > :r", r=last_run)
            sql("DELETE FROM eval.runs WHERE id > :r", r=last_run)
            sql("DELETE FROM eval.cases WHERE thread_id LIKE 'tr%'")


@pytest.fixture
def catalog() -> dict[str, int]:
    return flow.make_catalog(SPECS)


def say(text: str, psid: str = PSID) -> None:
    post(wh.text(psid, text))
    flow.run_jobs("decide")


def calls(gateway) -> list[dict]:
    return gateway.calls("/chat/completions")


def is_translation(call) -> bool:
    return call["body"]["response_format"]["json_schema"]["name"] == "translation"


def attempts(decision_id: int):
    return sql(
        "SELECT task, state, outcome, cost_micro FROM model_attempts WHERE decision_id = :d "
        "ORDER BY id", d=decision_id,
    ).all()  # fmt: skip


def test_a_translated_turn_chooses_from_english_and_replies_in_singlish(live, catalog):
    live.script({"cost": 0.00002}, {**PICK_LINK, "cost": 0.0004})
    post(wh.text(PSID, "hello"))  # the conversation exists; then the name is known
    sql("UPDATE conversations SET first_name = :n WHERE psid = :p", n=NAME, p=PSID)
    sql("UPDATE jobs SET status = 'done' WHERE kind = 'decide'")
    say(f"{LINK_TEXT} {NAME}")
    first, second = calls(live)
    assert is_translation(first) and not is_translation(second)
    sent = json.loads(first["body"]["messages"][1]["content"])["messages"]
    assert sent[-1].startswith(LINK_TEXT) and NAME not in json.dumps(first["body"])
    content = json.loads(second["body"]["messages"][1]["content"])
    assert content["turns"][-1]["text"] == f"EN: {sent[-1]}"  # the model reads English
    d = decisions(PSID)[-1]
    assert (d.status, d.translation_status) == ("selected", "ok")
    assert d.translation == f"EN: {sent[-1]}"
    assert outbound(PSID).language == "si-Latn"  # the reply stays in Singlish
    assert attempts(d.id) == [("select", "settled", "selected", 400),
                              ("translate", "settled", "translated", 20)]  # fmt: skip


def test_rules_and_other_languages_never_translate(live, catalog):
    say("plain please")  # a rule
    sql("UPDATE pages SET translate_languages = '{}' WHERE id = :p", p=PAGE)
    live.script(PICK_LINK)
    say(LINK_TEXT, psid="psid-other")
    assert [is_translation(c) for c in calls(live)] == [False]  # the selection only
    assert decisions("psid-other")[-1].translation is None


@pytest.mark.parametrize(
    ("step", "status"),
    [({"status": 500}, "rejected"), ({"content": "not json"}, "invalid"),
     ({"translations": ["one", "two"]}, "invalid")],
)  # fmt: skip
def test_a_failed_translation_falls_back_to_the_original(live, catalog, step, status):
    live.script(step, PICK_LINK)
    say(LINK_TEXT)
    content = json.loads(calls(live)[-1]["body"]["messages"][1]["content"])
    assert content["turns"][-1]["text"] == LINK_TEXT  # the original text
    d = decisions(PSID)[-1]
    assert (d.status, d.translation_status, d.translation) == ("selected", status, None)


def test_a_slow_translation_falls_back(live, catalog, monkeypatch):
    monkeypatch.setattr(translate, "TIMEOUT", 0.3)
    live.script({"delay": 1}, PICK_LINK)
    say(LINK_TEXT)
    d = decisions(PSID)[-1]
    assert (d.status, d.translation_status) == ("selected", "timeout")
    assert attempts(d.id)[1][:2] == ("translate", "uncertain")  # reservation kept (BUD-04)


def test_no_budget_for_the_translation_uses_the_original(live, catalog):
    # Room for the selection (4,050 micro-USD reserved) but not the translation as well.
    sql("UPDATE budget_periods SET cap_micro = 4100, settled_micro = 0, reserved_micro = 0 "
        "WHERE page_id = :p", p=PAGE)  # fmt: skip
    live.script(PICK_LINK)
    say(LINK_TEXT)
    d = decisions(PSID)[-1]
    assert (d.status, d.translation_status) == ("selected", "no_budget")
    assert len(calls(live)) == 1


def test_a_gateway_budget_refusal_pauses_and_hands_off(live, catalog):
    live.script({"status": 402})
    say(LINK_TEXT)
    assert len(calls(live)) == 1  # no selection call after the refusal
    assert open_handoff_reasons(PSID) == ["BUDGET_PAUSED"]
    assert sql("SELECT count(*) FROM automation_blockers WHERE kind = 'BUDGET' "
               "AND resolved_at IS NULL").scalar() == 1  # fmt: skip


def test_forgetting_a_customer_deletes_the_translation(live, catalog):
    live.script({}, PICK_LINK)
    say(LINK_TEXT)
    assert decisions(PSID)[-1].translation
    with transaction() as session:
        assert purge.forget(session, conversation_id=conv(PSID).id)["decisions"] == 1
    assert decisions(PSID)[-1].translation is None


def test_evaluation_with_translate(live, catalog, tmp_path):
    from tests.integration.test_evaluation import turn  # the same case builder

    turns_file = tmp_path / "turns.jsonl"
    turns_file.write_text(json.dumps(turn("tr1", 0, LINK_TEXT)) + "\n")
    out = tmp_path / "labels.csv"
    labels.main(["export", str(turns_file), str(out)])
    labels.main(["import", str(turns_file), str(out)])
    case = sql("SELECT id FROM eval.cases WHERE thread_id = 'tr1'").scalar()
    limit = sql("SELECT count(*) FROM eval.cases WHERE id <= :i", i=case).scalar()
    sql("UPDATE pages SET translate_languages = '{}' WHERE id = :p", p=PAGE)  # off live
    live.script({"cost": 0.00002}, {**PICK_LINK, "cost": 0.0004})
    run_id = run_eval.run("rules+model", limit=limit, translate=True)
    assert sql("SELECT translate FROM eval.runs WHERE id = :r", r=run_id).scalar() is True
    first, second = calls(live)  # translated whatever the switch, then the choice
    assert is_translation(first) and first["headers"]["authorization"] == "Bearer eval-key"
    content = json.loads(second["body"]["messages"][1]["content"])
    assert content["turns"][-1]["text"] == f"EN: {LINK_TEXT}"
    result = sql("SELECT r.path, r.choice, r.reason, r.cost_micro FROM eval.results r "
                 "JOIN eval.cases c ON c.id = r.case_id WHERE r.run_id = :r AND "
                 "c.thread_id = 'tr1'", r=run_id).one()  # fmt: skip
    assert tuple(result) == ("model", "T_LINK", None, 420)  # both calls' cost


def test_shadow_mode_follows_the_switch_and_writes_nothing_live(live, catalog, monkeypatch):
    from app.routing import shadow

    monkeypatch.setattr(get_settings(), "mode", "shadow")
    queued = []
    monkeypatch.setattr(shadow, "enqueue", queued.append)
    say(LINK_TEXT)
    d = decisions(PSID)[-1]
    assert (d.path, d.handoff_reason) == ("handoff", "NO_MATCH") and queued == [d.id]
    live.script({}, PICK_LINK)
    assert shadow.shadow_select(d.id) == "would_send"
    first, second = calls(live)
    assert is_translation(first) and first["headers"]["authorization"] == "Bearer eval-key"
    assert json.loads(second["body"]["messages"][1]["content"])["turns"][-1]["text"].startswith(
        "EN: "
    )
    assert decisions(PSID)[-1].translation is None  # shadow never touches live rows


def test_the_switch_needs_an_evaluation_run_with_translation(live, catalog):
    from app import pages

    sql("UPDATE pages SET translate_languages = '{}' WHERE id = :p", p=PAGE)
    page = sql("SELECT * FROM pages WHERE id = :p", p=PAGE).one()
    common = {"name": page.name, "languages": list(page.languages),
              "model_languages": ["si-Latn", "en"], "human_label": page.menu_human_label,
              "start_message_key": None}  # fmt: skip
    with transaction() as session, pytest.raises(pages.PageError, match="needs an evaluation"):
        pages.update_page(session, PAGE, catalog["user"], translate_languages=["si-Latn"],
                          **common)  # fmt: skip
    # A finished run with translation, scoring 20 Singlish cases on this Page.
    run = sql("INSERT INTO eval.runs (route, page, translate, finished_at) VALUES "
              "('rules+model', :p, true, now()) RETURNING id", p=PAGE).scalar()  # fmt: skip
    for n in range(25):
        case = sql(
            "INSERT INTO eval.cases (thread_id, turn_index, split, text, expected_language, "
            "acceptable_keys, handoff_required, source) VALUES (:t, 0, 'tune', 'x', 'si-Latn', "
            "'{T_LINK}', false, 'synthetic') RETURNING id", t=f"tr-gate-{n}",
        ).scalar()  # fmt: skip
        # Five of them failed: they are not scored, so 20 are needed besides them.
        reason = "model_timeout" if n < 5 else None
        sql("INSERT INTO eval.results (run_id, case_id, path, choice, reason) VALUES "
            "(:r, :c, 'model', 'T_LINK', :why)", r=run, c=case, why=reason)  # fmt: skip
    with transaction() as session:
        tested = pages.translation_tested(session, PAGE)
        pages.update_page(session, PAGE, catalog["user"], translate_languages=["si-Latn"],
                          **common)  # fmt: skip
    assert tested["si-Latn"]["scored"] == 20 and tested["si-Latn"]["precision"] == 100.0
    with transaction() as session:
        assert pages.translation_tested(session, PAGE, translate=False) == {}  # no baseline
    assert sql("SELECT translate_languages FROM pages WHERE id = :p", p=PAGE).scalar() == [
        "si-Latn"
    ]
    # Switching the AI off for the language switches translation off too.
    with transaction() as session:
        pages.update_page(session, PAGE, catalog["user"], **{**common,
                          "model_languages": ["en"]})  # fmt: skip
    assert sql("SELECT translate_languages FROM pages WHERE id = :p", p=PAGE).scalar() == []


def test_a_crash_during_the_translation_settles_both_attempts(live, catalog):
    from app.routing import decide as decide_module

    post(wh.text(PSID, LINK_TEXT))
    sql("UPDATE jobs SET due_at = now() WHERE kind = 'decide'")
    job_id = sql("SELECT id FROM jobs WHERE kind = 'decide' ORDER BY id DESC LIMIT 1").scalar()
    from app.jobs.locks import conversation_lock

    with transaction() as session:  # phase A only: the worker dies before phase B
        conversation_lock(session, conv(PSID).id, wait=True)
        event = sql("SELECT ref_id FROM jobs WHERE id = :j", j=job_id).scalar()
        decide_module.decide(session, event)
    d = decisions(PSID)[-1]
    assert d.status == "awaiting_model"
    with transaction() as session:
        from app.db.models.decisions import Decision

        conversation_lock(session, conv(PSID).id, wait=True)
        decide_module.recover(session, session.get(Decision, d.id))
    assert [row[:2] for row in attempts(d.id)] == [("select", "uncertain"),
                                                  ("translate", "uncertain")]  # fmt: skip


def test_the_translation_input_is_kept_within_its_bound():
    content = {"turns": [{"from": "customer", "text": "x" * 3000},
                         {"from": "bot", "message_key": "K"},
                         {"from": "customer", "text": "latest"}]}  # fmt: skip
    kept = translate.fit_input(content, 200)
    assert translate.customer_texts(kept) == ["latest"]
    assert translate.customer_texts(translate.fit_input(content, 100_000)) == ["x" * 3000, "latest"]
