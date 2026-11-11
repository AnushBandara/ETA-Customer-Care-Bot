"""eval/prepare.py on a small made-up export in Facebook's format (plan S17.1). No real data.

Facebook writes UTF-8 bytes as Latin-1, so the fixtures do the same (`mangle`).
"""

import importlib.util
import json
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "prepare", Path(__file__).parents[2] / "eval" / "prepare.py"
)
prepare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(prepare)

PAGE = "ETA Games"
OPENER = "කොහොමද app එක ගන්නේ?"


def mangle(text: str) -> str:
    return text.encode("utf8").decode("latin1")


def message(sender: str, ms: int, content: str | None = None, **media) -> dict:
    m = {"sender_name": mangle(sender), "timestamp_ms": ms, **media}
    if content is not None:
        m["content"] = mangle(content)
    return m


def write_thread(root: Path, folder: str, customer: str, messages: list[dict], parts: int = 1):
    """A thread folder; newest first like the export, split over `parts` files."""
    path = root / "inbox" / folder
    path.mkdir(parents=True)
    ordered = sorted(messages, key=lambda m: -m["timestamp_ms"])
    for n in range(parts):
        body = {"participants": [{"name": mangle(customer)}, {"name": PAGE}],
                "messages": ordered[n::parts]}  # fmt: skip
        (path / f"message_{n + 1}.json").write_text(json.dumps(body), encoding="utf-8")


@pytest.fixture
def export(tmp_path):
    root = tmp_path / "messages"
    write_thread(root, "kamalperera_1", "Kamal Perera", [
        message("Kamal Perera", 1000, OPENER),
        message(PAGE, 2000, "Hari Kamal, link eka https://get.example.com/app"),
        message("Kamal Perera", 3000, "mage number 077 123 4567"),
        message("Kamal Perera", 3500, "kamal@example.com ekata ewanna"),
        message(PAGE, 4000, "Hari"),
        message("Kamal Perera", 5000, "Kamal Perera sent a photo.", photos=[{"uri": "x.jpg"}]),
        message(PAGE, 5100, "Kamal Perera replied to an ad."),
        message("Kamal Perera", 5200, "You missed a call from ETA Games."),
        message(PAGE, 5300, "Auto-label added: Lead stage set to intake."),
    ], parts=2)  # fmt: skip
    write_thread(root, "nimal_2", "නිමල් Silva", [
        message("නිමල් Silva", 1000, OPENER),
        message(PAGE, 1500, "Ok"),
        message("නිමල් Silva", 2000, "මම නිමල්ට කිව්වා​"),
        message("නිමල් Silva", 2100),  # a reaction or unsent message: no content, no media
    ])  # fmt: skip
    write_thread(root, "x_3", "Dilini", [message("Dilini", 1000, "hello")])
    return root


def rows(out: Path) -> list[dict]:
    return [json.loads(line) for line in (out / "turns.jsonl").read_text().splitlines()]


def test_prepare_writes_anonymized_turns_and_counts(export, tmp_path, capsys):
    out = tmp_path / "data"
    assert prepare.main([str(export), str(out)]) == 0
    printed = capsys.readouterr().out.strip()
    assert printed.startswith("threads=3 turns=6 heldout=")
    assert printed.endswith("opener=2 media=1")
    text = (out / "turns.jsonl").read_text()
    for secret in ("Kamal", "Perera", "නිමල්", "Silva", "Dilini", "077", "kamal@", "get.example"):
        assert secret not in text, secret
    by_thread: dict[str, list[dict]] = {}
    for row in rows(out):
        by_thread.setdefault(row["thread_id"], []).append(row)
    kamal = next(t for t in by_thread.values() if len(t) == 3)
    assert [r["text"] for r in kamal] == [OPENER, "<EMAIL> ekata ewanna", ""]
    assert [r["opener"] for r in kamal] == [True, False, False]
    assert kamal[1]["context"][-1] == {
        "from": "customer",
        "text": "mage number <PHONE>",
        "media": [],
    }
    assert kamal[1]["context"][1] == {"from": "page", "text": "Hari <NAME>, link eka <URL>",
                                      "media": []}  # fmt: skip
    assert kamal[2]["attachment_types"] == ["image"] and kamal[2]["turn_index"] == 2
    # The Page's answer to each turn, anonymized; none after the last (only notices follow).
    assert [r["reply"] for r in kamal] == ["Hari <NAME>, link eka <URL>", "Hari", ""]
    assert len({r["split"] for r in kamal}) == 1  # a whole thread in one split
    nimal = next(t for t in by_thread.values() if t[0]["text"] == OPENER and t is not kamal)
    assert nimal[1]["text"] == "මම <NAME>ට කිව්වා"  # suffix kept, zero-width space removed
    assert nimal[0]["reply"] == "Ok"


def test_thread_ids_are_stable_between_runs_and_secret(export, tmp_path):
    out = tmp_path / "data"
    prepare.prepare(export, out)
    first = [r["thread_id"] for r in rows(out)]
    prepare.prepare(export, out)
    assert [r["thread_id"] for r in rows(out)] == first
    other = tmp_path / "other"
    prepare.prepare(export, other)  # a new salt: new ids
    assert not set(first) & {r["thread_id"] for r in rows(other)}
    assert all(len(t) == 16 for t in first) and not any("kamal" in t for t in first)


@pytest.mark.parametrize(
    ("text", "tokens", "result"),
    [("Hi KAMAL, Kamalawathi here", ["Kamal"], "Hi <NAME>, Kamalawathi here"),
     ("call +94771234567 or 0771234567", [], "call <PHONE> or <PHONE>"),
     ("see www.example.lk/x and http://a.b/c", [], "see <URL> and <URL>"),
     ("order 12345 ok", [], "order 12345 ok"),
     ("No0771234567la", [], "No<PHONE>la"), ("අංකය0771234567ට", [], "අංකය<PHONE>ට"),
     ("mail a.b+c@d.co.uk", [], "mail <EMAIL>")],
)  # fmt: skip
def test_anonymize(text, tokens, result):
    assert prepare.anonymize(text, tokens) == result


def test_name_tokens_longest_first():
    assert prepare.name_tokens(["Kamala Perera", "K. Kamal"]) == ["Kamala", "Perera", "Kamal"]
    # Short pieces and everyday words are not masked: they would corrupt the text.
    assert prepare.name_tokens(["Ok Boy", "Sri Lal", "Mr Bo"]) == ["Lal"]


def test_fix_leaves_proper_text_alone():
    assert prepare.fix("ok ✓") == "ok ✓"
    assert prepare.fix(mangle("හරි")) == "හරි"


def test_an_empty_export(tmp_path):
    assert prepare.prepare(tmp_path / "none", tmp_path / "out") == {
        "threads": 0, "turns": 0, "heldout": 0, "opener": 0, "media": 0,
    }  # fmt: skip


def test_split_is_about_half():
    splits = [prepare.split_of(f"{n:016x}") for n in range(1000)]
    assert 400 < splits.count("heldout") < 600
