"""Evaluation helpers that need no database (plan S17): sampling, pre-labels, report math."""

import pytest

from app.evaluation import labels, report, run_eval
from app.routing.sensitive import Term


def row(i: int, text: str = "hello there friend", **extra) -> dict:
    return {"thread_id": f"t{i}", "turn_index": 0, "text": text, "opener": False,
            "attachment_types": None, "context": [], **extra}  # fmt: skip


def test_sample_caps_openers_and_media_and_balances_languages():
    rows = ([row(i, opener=True) for i in range(50)]
            + [row(100 + i, text="", attachment_types=["image"]) for i in range(50)]
            + [row(200 + i, text="mata link eka ewanna") for i in range(50)]
            + [row(300 + i, text="please send me the app link") for i in range(3)])  # fmt: skip
    chosen = labels.sample(rows, 40)
    groups = [labels.group(r) for r in chosen]
    assert len(chosen) == 40 and groups.count("opener") == 4 and groups.count("media") == 4
    assert groups.count("en") == 3  # all a sparse group has
    assert labels.sample(rows, 40) == chosen  # the same every time
    assert len(labels.sample(rows[:2], 40)) == 2


def test_prelabel():
    terms = [Term("zz pay", "payment"), Term("admin", "human")]
    assert labels.prelabel(row(1, text="", attachment_types=["audio"]), terms)["reason"] == "MEDIA"
    assert labels.prelabel(row(1, text="zz pay karanne"), terms)["reason"] == "SENSITIVE_TOPIC"
    assert labels.prelabel(row(1, text="admin please"), terms)["reason"] == "HUMAN_REQUESTED"
    context = [{"from": "customer", "text": "mata app eka ewanna"}, {"from": "page", "text": "Ok"}]
    plain = labels.prelabel(row(1, text="ok", context=context), terms)
    assert plain == {"expected_language": "si-Latn", "acceptable_keys": "", "handoff_required": "",
                     "reason": ""}  # fmt: skip
    assert labels.prelabel(row(1, text="ok"), terms)["expected_language"] == ""
    # Silver label: the message the Page's own reply matches (S21).
    keys = {"SEND_LINK": ["download now"]}
    sent = labels.prelabel(row(1, text="link eka", reply="Tap Download now"), terms, keys)
    assert (sent["acceptable_keys"], sent["handoff_required"]) == ("SEND_LINK", "no")
    free = labels.prelabel(row(1, text="link eka", reply="Hari"), terms, keys)
    assert (free["acceptable_keys"], free["handoff_required"]) == ("", "")
    image = labels.prelabel(row(1, text="", attachment_types=["image"], reply="download now"),
                            terms, keys)  # fmt: skip
    assert (image["acceptable_keys"], image["reason"]) == ("", "MEDIA")  # a handoff wins
    # The client's script: another message counts as right too.
    equal = labels.prelabel(row(1, text="link eka", reply="Tap Download now"), terms, keys,
                            {"SEND_LINK": ["OFFER_LINK"]})  # fmt: skip
    assert equal["acceptable_keys"] == "SEND_LINK OFFER_LINK"


def test_also_right_file(tmp_path):
    assert labels.load_also_right(tmp_path / "missing.yaml") == {}
    assert labels.load_also_right(None) == {}
    shipped = labels.load_also_right(labels.ALSO_RIGHT)
    assert shipped["SEND_LINK"] == ["OFFER_LINK"]
    for bad in ("BONUS: DEPOSIT_HOW\n", "- BONUS\n", "BONUS: [1]\n"):
        (tmp_path / "bad.yaml").write_text(bad)
        with pytest.raises(ValueError, match="needs a list"):
            labels.load_also_right(tmp_path / "bad.yaml")


@pytest.mark.parametrize(
    ("values", "p", "result"),
    [([], 0.5, None), ([100, 200], 0.5, 100), ([100, 200], 0.95, 200),
     (list(range(1, 21)), 0.95, 19), ([7], 0.5, 7)],
)  # fmt: skip
def test_percentile_is_nearest_rank(values, p, result):
    assert report.percentile(values, p) == result


def result(**fields) -> report.Row:
    base = {"sent": False, "path": "handoff", "reason": None, "choice": "HANDOFF",
            "language": "en", "expected_language": "en", "acceptable_keys": [],
            "handoff_required": None, "opener": False, "latency_ms": 10,
            "cost_micro": None}  # fmt: skip
    return report.Row(**{**base, **fields})


def test_metrics():
    rows = [
        result(sent=True, path="rule", choice="A", acceptable_keys=["A"]),
        result(sent=True, path="model", choice="B", acceptable_keys=["A"], cost_micro=300),
        result(sent=True, path="model", choice="A", handoff_required=True, language="si",
               cost_micro=200),
        result(path="model", reason="model_timeout"),
        result(handoff_required=True, reason="IMAGE"),
        result(reason="eval_error:ValueError", latency_ms=None),
    ]  # fmt: skip
    m = report.metrics("all", rows)
    assert (m["cases"], m["labeled"], m["sent"], m["precision_n"]) == (6, 4, 3, 3)
    assert m["precision"] == pytest.approx(1 / 3)
    assert m["wrong_language"] == pytest.approx(1 / 3) and m["handoff_recall"] == 0.5
    assert (m["model_calls"], m["cost_unknown"], m["model_failures"], m["errors"]) == (3, 1, 1, 1)
    assert m["cost_usd"] == pytest.approx(0.0005) and m["latency_p50_ms"] == 10
    empty = report.metrics("none", [])
    assert empty["coverage"] is None and empty["latency_p95_ms"] is None


@pytest.mark.parametrize(
    ("field", "value", "shown"),
    [("coverage", 0.4346, "43.5%"), ("cost_usd", 0.000321, "$0.000321"), ("cases", 12, "12"),
     ("precision", None, "—")],
)  # fmt: skip
def test_shown(field, value, shown):
    assert report.shown(field, value) == shown


def test_page_key():
    keys = {"OFFER_LINK": ["link eka ewannada"], "SEND_LINK": ["download now"]}
    assert run_eval.page_key("Hari, LINK EKA EWANNADA?", keys) == "OFFER_LINK"
    assert run_eval.page_key("Tap Download Now", keys) == "SEND_LINK"
    assert run_eval.page_key("Hi", keys) is None
