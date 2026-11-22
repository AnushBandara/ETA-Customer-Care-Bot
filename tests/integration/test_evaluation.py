"""Evaluation tooling against PostgreSQL and the fake Gateway (plan S17.2-17.4).

Labels go from made-up turns to a CSV and back into `eval.cases`; runs go through the real
`decide`; reports come from the results. No customer data: every turn here is invented.
"""

import csv
import json

import pytest
from pydantic import SecretStr

from app.config import get_settings
from app.evaluation import labels, report, run_eval
from app.jobs import tasks
from tests.support import flow
from tests.support.flow import sql

SPECS = {
    "T_PLAIN": {
        "variants": {"si-Latn": {"text": "Menna"}, "en": {"text": "Here it is"}},
        "triggers": [{"phrase": "plain please"}],
    },
    "T_LINK": {
        "model_available": True,
        "description": "Sends the app download link when the customer asks how to get the app.",
        "variants": {"si-Latn": {"text": "Menna link eka"}, "en": {"text": "Here is the link"}},
    },
}
LIVE = ("conversations", "events", "decisions", "handoffs", "outbound_messages", "jobs",
        "contact_labels", "model_attempts")  # fmt: skip


def turn(tid: str, index: int, text: str, *, opener=False, media=None, context=None,
         split="heldout") -> dict:  # fmt: skip
    return {"thread_id": tid, "turn_index": index, "split": split, "text": text,
            "attachment_types": media, "context": context or [], "opener": opener}  # fmt: skip


TURNS = [
    turn("t1", 0, "plain please", opener=True),
    turn("t2", 0, "mata app eka download karanna one", split="tune"),
    turn("t3", 1, "", media=["image"]),
    turn("t4", 0, "zz pay kohomada karanne"),
    turn("t5", 2, "hari", context=[{"from": "customer", "text": "ok", "media": []},
                                   {"from": "customer", "text": "Can you send the link please",
                                    "media": []}, {"from": "page", "text": "Sure", "media": []}]),
]  # fmt: skip


@pytest.fixture(autouse=True)
def evaluation(monkeypatch):
    monkeypatch.setattr(tasks, "publish", lambda *args: True)
    last = {t: sql(f"SELECT coalesce(max(id), 0) FROM eval.{t}").scalar()  # noqa: S608
            for t in ("cases", "runs", "results")}  # fmt: skip
    with flow.cleaned():
        sql("INSERT INTO sensitive_terms (normalized_term, topic) VALUES ('zz pay', 'payment')")
        try:
            yield
        finally:
            for table in ("results", "runs", "cases"):
                sql(f"DELETE FROM eval.{table} WHERE id > :i", i=last[table])  # noqa: S608


@pytest.fixture
def catalog():
    return flow.make_catalog(SPECS)


@pytest.fixture
def turns_file(tmp_path):
    path = tmp_path / "turns.jsonl"
    path.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in TURNS))
    return path


def counts() -> dict[str, int]:
    return {t: sql(f"SELECT count(*) FROM {t}").scalar() for t in LIVE}  # noqa: S608


def read_csv(path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, labels.COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


# --- labels --------------------------------------------------------------------------------


def test_export_pre_labels_a_balanced_sample(turns_file, tmp_path):
    out = tmp_path / "labels.csv"
    assert labels.main(["export", str(turns_file), str(out)]) == 0
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")  # Excel keeps Sinhala intact
    rows = {r["case"]: r for r in read_csv(out)}
    assert len(rows) == len(TURNS)
    assert rows["t3:1"]["handoff_required"] == "yes" and rows["t3:1"]["reason"] == "MEDIA"
    assert rows["t3:1"]["media"] == "image"
    assert (rows["t4:0"]["handoff_required"], rows["t4:0"]["reason"]) == ("yes", "SENSITIVE_TOPIC")
    assert rows["t2:0"]["expected_language"] == "si-Latn" and rows["t2:0"]["handoff_required"] == ""
    assert rows["t5:2"]["expected_language"] == "en"  # from the clear turn before "hari"
    assert rows["t5:2"]["context"] == (
        "customer: ok | customer: Can you send the link please | page: Sure"
    )
    assert rows["t1:0"]["opener"] == "yes" and rows["t1:0"]["acceptable_keys"] == ""
    assert {r["notes"] for r in rows.values()} == {"auto pre-label"}


def test_import_checks_every_row_then_loads_and_updates(turns_file, tmp_path, catalog, capsys):
    out = tmp_path / "labels.csv"
    labels.main(["export", str(turns_file), str(out)])
    rows = read_csv(out)
    by_case = {r["case"]: r for r in rows}
    by_case["t1:0"] |= {"acceptable_keys": "T_PLAIN", "handoff_required": "no"}
    by_case["t2:0"] |= {"acceptable_keys": "T_LINK, T_PLAIN", "handoff_required": "No"}
    wrong = ({"case": "nope:0"}, {"expected_language": "fr"}, {"handoff_required": "maybe"},
             {"acceptable_keys": "T_NONE"})  # fmt: skip
    bad = [*rows, *({**rows[0], **change} for change in wrong)]
    write_csv(out, bad)
    assert labels.main(["import", str(turns_file), str(out)]) == 1
    errors = capsys.readouterr().err
    for words in ("row 7: unknown case 'nope:0'", "row 8: language must be", "row 9: handoff",
                  "row 10: unknown message keys T_NONE"):  # fmt: skip
        assert words in errors
    assert sql("SELECT count(*) FROM eval.cases WHERE thread_id LIKE 't_'").scalar() == 0

    write_csv(out, rows)
    assert labels.main(["import", str(turns_file), str(out)]) == 0
    case = sql("SELECT * FROM eval.cases WHERE thread_id = 't2'").one()
    assert (case.acceptable_keys, case.handoff_required, case.split, case.source) == (
        ["T_LINK", "T_PLAIN"], False, "tune", "export",
    )  # fmt: skip
    media = sql("SELECT * FROM eval.cases WHERE thread_id = 't3'").one()
    assert (media.text, media.attachment_types, media.handoff_required) == ("", ["image"], True)
    context = sql("SELECT context FROM eval.cases WHERE thread_id = 't5'").scalar()
    assert [m["from"] for m in context] == ["customer", "customer", "page"]

    by_case["t2:0"]["acceptable_keys"] = "T_LINK"
    write_csv(out, rows)
    labels.main(["import", str(turns_file), str(out)])  # a correction updates the labels
    assert sql("SELECT acceptable_keys FROM eval.cases WHERE thread_id = 't2'").scalar() == [
        "T_LINK"
    ]
    assert sql("SELECT count(*) FROM eval.cases WHERE thread_id LIKE 't_'").scalar() == 5


# --- runs ----------------------------------------------------------------------------------


@pytest.fixture
def cases(turns_file, tmp_path, catalog):
    out = tmp_path / "labels.csv"
    labels.main(["export", str(turns_file), str(out)])
    rows = read_csv(out)
    keys = {"t1:0": ("T_PLAIN", "no"), "t2:0": ("T_LINK", "no"), "t5:2": ("T_LINK", "no")}
    for row in rows:
        if row["case"] in keys:
            row["acceptable_keys"], row["handoff_required"] = keys[row["case"]]
    write_csv(out, rows)
    labels.main(["import", str(turns_file), str(out)])


def results(run_id: int) -> dict[str, tuple]:
    rows = sql(
        "SELECT c.thread_id, r.path, r.language, r.choice, r.reason, r.cost_micro "
        "FROM eval.results r JOIN eval.cases c ON c.id = r.case_id WHERE r.run_id = :r",
        r=run_id,
    ).all()
    return {row[0]: tuple(row[1:]) for row in rows}


def test_rules_run_uses_the_real_routing_and_keeps_nothing_live(cases, capsys):
    sql("INSERT INTO automation_blockers (kind) VALUES ('MANUAL_PAUSE')")  # live pause: ignored
    before = counts()
    assert run_eval.main(["--route", "rules"]) == 0
    run_id = int(capsys.readouterr().out.split()[1])
    assert results(run_id) == {
        "t1": ("rule", "en", "T_PLAIN", None, None),
        "t2": ("handoff", "si-Latn", "HANDOFF", "NO_MATCH", None),
        "t3": ("handoff", None, "HANDOFF", "IMAGE", None),
        "t4": ("handoff", "si-Latn", "HANDOFF", "SENSITIVE_TOPIC", None),
        "t5": ("handoff", "en", "HANDOFF", "NO_MATCH", None),  # a bare "hari" never sends
    }
    assert counts() == before
    run = sql("SELECT * FROM eval.runs WHERE id = :r", r=run_id).one()
    assert (run.route, run.model, run.finished_at is not None) == ("rules", None, True)


def test_runs_can_take_a_split_and_a_limit(cases):
    run_id = run_eval.run("rules", split="tune")
    assert set(results(run_id)) == {"t2"}
    assert len(results(run_eval.run("rules", limit=2))) == 2
    with pytest.raises(ValueError, match="route must be"):
        run_eval.run("model")


@pytest.fixture
def gateway(monkeypatch, fake_gateway):
    settings = get_settings()
    values = {"ai_model": "test-model", "ai_price_version": "test-v1",
              "ai_gateway_base_url": f"{fake_gateway.url}/v1",
              "ai_gateway_key_live": SecretStr("live-key"),
              "ai_gateway_key_eval": SecretStr("eval-key")}  # fmt: skip
    for name, value in values.items():
        monkeypatch.setattr(settings, name, value)
    return fake_gateway


def test_rules_and_model_run_uses_the_evaluation_key(cases, gateway):
    gateway.script({"language": "si-Latn", "choice": "T_LINK", "suitability": "high",
                    "cost": 0.000321})  # fmt: skip
    before = counts()
    run_id = run_eval.run("rules+model")
    found = results(run_id)
    assert found["t2"] == ("model", "si-Latn", "T_LINK", None, 321)
    assert found["t1"][:3] == ("rule", "en", "T_PLAIN")  # rules first, no model call
    assert found["t3"][3] == "IMAGE"
    [call] = gateway.calls("/chat/completions")  # only t2 reaches the model
    assert call["headers"]["authorization"] == "Bearer eval-key"
    assert "providerOptions" not in call["body"]  # no billed Gateway tags (§10.1)
    assert counts() == before  # no live model attempt, decision, or reply kept
    run = sql("SELECT * FROM eval.runs WHERE id = :r", r=run_id).one()
    assert (run.model, run.price_version) == ("test-model", "test-v1")
    assert run.note.startswith("prompt ")


def test_a_decision_model_run_keeps_the_probability(cases, gateway, monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_api", "decisions")
    gateway.script({"language": "si-Latn", "choice": "T_LINK", "probability": 0.81})
    run_id = run_eval.run("rules+model")
    rows = dict(sql(
        "SELECT c.thread_id, r.probability FROM eval.results r "
        "JOIN eval.cases c ON c.id = r.case_id WHERE r.run_id = :r", r=run_id,
    ).all())  # fmt: skip
    assert rows["t2"] == pytest.approx(0.81)
    assert rows["t1"] is None  # a rule answer has no probability


def test_model_answers_that_must_not_send_are_handoffs(cases, gateway):
    gateway.script({"language": "si-Latn", "choice": "HANDOFF", "suitability": "high"})
    assert results(run_eval.run("rules+model", split="tune"))["t2"][3] == "MODEL_HANDOFF"


def test_the_model_can_be_named(monkeypatch):
    monkeypatch.setattr(run_eval, "run", lambda *args: 7)
    monkeypatch.setenv("AI_MODEL", "before")
    get_settings.cache_clear()
    try:
        assert run_eval.main(["--route", "rules+model", "--model", "challenger/x"]) == 0
        assert get_settings().ai_model == "challenger/x"
    finally:
        monkeypatch.delenv("AI_MODEL")
        get_settings.cache_clear()


# --- report --------------------------------------------------------------------------------


def test_report_from_a_run(cases, tmp_path, capsys):
    run_id = run_eval.run("rules")
    assert report.main([str(run_id), "--out", str(tmp_path)]) == 0
    printed = capsys.readouterr().out
    html_path = next(tmp_path.glob(f"report-run{run_id}-*.html"))
    assert str(html_path) in printed
    table = {r["group"]: r for r in read_csv(next(tmp_path.glob(f"report-run{run_id}-*.csv")))}
    every = table["all"]
    assert (every["cases"], every["labeled"], every["sent"]) == ("5", "5", "1")
    assert every["precision"] == "1.0" and every["precision_n"] == "1"
    assert every["handoff_recall"] == "1.0" and every["handoff_required"] == "2"
    assert table["opener"]["cases"] == "1" and table["other than opener"]["cases"] == "4"
    page = html_path.read_text()
    assert "route rules" in page and "100.0%" in page and "plain please" not in page
    assert report.main(["999999999", "--out", str(tmp_path)]) == 1
    assert "No report: no run 999999999" in capsys.readouterr().err


def test_page_wording_counts_as_the_earlier_message(tmp_path):
    flow.make_catalog({**SPECS, "T_NEXT": {
        "variants": {"si-Latn": {"text": "Next"}, "en": {"text": "Next"}},
        "triggers": [{"phrase": "ow", "after_key": "T_PLAIN", "window_min": 60}],
    }})  # fmt: skip
    offer = "Hari! Oya gawa app eka DTHIYENAWADA?"
    context = [{"from": "customer", "text": "mata app eka one", "media": []},
               {"from": "page", "text": offer, "media": []}]  # fmt: skip
    turns_file = tmp_path / "turns.jsonl"
    turns_file.write_text(json.dumps(turn("t9", 1, "ow", context=context)) + "\n")
    out = tmp_path / "labels.csv"
    labels.main(["export", str(turns_file), str(out)])
    labels.main(["import", str(turns_file), str(out)])
    keys = tmp_path / "page_keys.yaml"
    keys.write_text("T_PLAIN: ['gawa app eka dthiyenawada']\nT_OTHER: ['never']\n")
    case = sql("SELECT id FROM eval.cases WHERE thread_id = 't9'").scalar()
    limit = sql("SELECT count(*) FROM eval.cases WHERE id <= :i", i=case).scalar()
    found = results(run_eval.run("rules", limit=limit, page_keys=keys))
    assert found["t9"][2] == "T_NEXT"  # "ow" after the mapped Page reply
    assert results(run_eval.run("rules", limit=limit, page_keys=None))["t9"][2] == "HANDOFF"
    assert run_eval.load_page_keys(tmp_path / "missing.yaml") == {}


def test_the_model_sees_a_mapped_page_reply_as_a_bot_turn(tmp_path, catalog, gateway):
    context = [{"from": "customer", "text": "mata app eka one", "media": []},
               {"from": "page", "text": "Oya gawa app eka dthiyenawada?", "media": []}]  # fmt: skip
    turns_file = tmp_path / "turns.jsonl"
    turns_file.write_text(json.dumps(turn("t9", 1, "hmm mokakda", context=context)) + "\n")
    out = tmp_path / "labels.csv"
    labels.main(["export", str(turns_file), str(out)])
    labels.main(["import", str(turns_file), str(out)])
    keys = tmp_path / "page_keys.yaml"
    keys.write_text("T_PLAIN: ['gawa app eka dthiyenawada']\n")
    gateway.script({"language": "si-Latn", "choice": "HANDOFF", "suitability": "high"})
    before = counts()
    case = sql("SELECT id FROM eval.cases WHERE thread_id = 't9'").scalar()
    limit = sql("SELECT count(*) FROM eval.cases WHERE id <= :i", i=case).scalar()
    run_eval.run("rules+model", limit=limit, page_keys=keys)
    body = json.dumps(gateway.calls("/chat/completions")[-1]["body"], ensure_ascii=False)
    assert '{\\"from\\": \\"bot\\", \\"message_key\\": \\"T_PLAIN\\"}' in body
    assert "dthiyenawada" not in body  # staff text never reaches the model
    assert counts() == before  # the staged send is rolled back


def test_a_broken_case_is_recorded_and_the_run_goes_on(cases, monkeypatch):
    real = run_eval.evaluate

    def flaky(case, route, page_id, keys, *rest):
        if case.thread_id == "t2":
            raise ValueError("broken")
        return real(case, route, page_id, keys, *rest)

    monkeypatch.setattr(run_eval, "evaluate", flaky)
    found = results(run_eval.run("rules"))
    assert found["t2"][3] == "eval_error:ValueError" and found["t1"][2] == "T_PLAIN"


def test_a_spent_evaluation_budget_stops_the_run(cases, gateway, capsys):
    gateway.script({"status": 402})
    run_id = run_eval.run("rules+model")
    assert "stopped early" in capsys.readouterr().err
    found = results(run_id)
    assert found["t2"][3] == "model_budget_rejected"
    run = sql("SELECT * FROM eval.runs WHERE id = :r", r=run_id).one()
    assert "stopped early" in run.note and run.finished_at is not None
