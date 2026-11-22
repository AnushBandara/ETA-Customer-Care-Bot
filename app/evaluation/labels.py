"""The labeling round trip for evaluation cases (plan S17.2, EVAL-01).

    python -m app.evaluation.labels export eval/data/turns.jsonl eval/data/labels.csv
    python -m app.evaluation.labels import eval/data/turns.jsonl eval/data/labels.csv

`export` picks a balanced sample of the anonymized turns from eval/prepare.py and pre-labels
it on this machine with the bot's own detectors: the expected language (this turn, else the
last clear one before it), and a handoff for media and sensitive terms. Otherwise the
acceptable key is the predefined message the Page's own reply matches (eval/page_keys.yaml),
a silver label (S21); a reply that matches none leaves the case unlabeled. The messages
`eval/also_right.yaml` lists for that message count as right too (the client's script). The fluent
reviewer corrects the whole file.
Pre-labels come from the same code the rules route uses, so only reviewed labels give a
fair score. The CSV opens in Excel with Sinhala intact (UTF-8 with a byte order mark).

`import` checks every row first and imports nothing if any row is wrong. Rows go into
`eval.cases` with the context and media from turns.jsonl, keyed by thread and turn, so a
later import updates the labels.
"""

import argparse
import csv
import hashlib
import json
import sys
from collections.abc import Iterable
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models.eval import EvalCase
from app.db.models.messages import Message
from app.db.session import transaction
from app.evaluation.run_eval import PAGE_KEYS, load_page_keys, page_key
from app.messages.validate import LANGUAGES
from app.routing.language import detect
from app.routing.normalize import normalize
from app.routing.sensitive import HUMAN, Term, load_terms, match

ALSO_RIGHT = Path("eval/also_right.yaml")
SAMPLE = 400
CAP_SHARE = 10  # openers and media turns: at most 1 in 10 of the sample each
SHOWN_CONTEXT = 4
COLUMNS = ("case", "split", "opener", "media", "context", "text", "expected_language",
           "acceptable_keys", "handoff_required", "reason", "notes")  # fmt: skip
YES, NO = "yes", "no"


def read_turns(path: Path) -> dict[tuple[str, int], dict]:
    with path.open(encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]
    return {(r["thread_id"], r["turn_index"]): r for r in rows}


def _order(row: dict) -> str:
    return hashlib.sha256(f"{row['thread_id']}:{row['turn_index']}".encode()).hexdigest()


def group(row: dict) -> str:
    if row["opener"]:
        return "opener"
    if row["attachment_types"]:
        return "media"
    return detect(row["text"]).language  # si, si-Latn, en, or unknown


def sample(rows: Iterable[dict], size: int = SAMPLE) -> list[dict]:
    """The same turns every time: one from each group in turn, so sparse languages get as
    many as they have up to an equal share. Openers and media stay at 1 in 10 each."""
    groups: dict[str, list[dict]] = {}
    for row in sorted(rows, key=_order):
        groups.setdefault(group(row), []).append(row)
    caps = {"opener": size // CAP_SHARE, "media": size // CAP_SHARE}
    for name, cap in caps.items():
        groups[name] = groups.get(name, [])[:cap]
    chosen: list[dict] = []
    while len(chosen) < size and any(groups.values()):
        for name in sorted(groups):
            if groups[name] and len(chosen) < size:
                chosen.append(groups[name].pop(0))
    return chosen


def load_also_right(path: Path | None) -> dict[str, list[str]]:
    """Message key → the keys that count as right with it. A badly shaped file is an error."""
    if path is None or not path.exists():
        return {}
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(doc, dict) or not all(
        isinstance(v, list) and all(isinstance(k, str) for k in v) for v in doc.values()
    ):
        raise ValueError(
            f"{path}: each message key needs a list of keys, like BONUS: [DEPOSIT_HOW]"
        )
    return doc


def prelabel(row: dict, terms: Iterable[Term], page_keys: dict | None = None,
             also_right: dict | None = None) -> dict[str, str]:  # fmt: skip
    language = detect(row["text"])
    expected = language.language if language.confident else ""
    if not expected:  # the last clear language before this turn
        for earlier in reversed(row["context"]):
            found = detect(earlier["text"]) if earlier["from"] == "customer" else None
            if found is not None and found.confident:
                expected = found.language
                break
    labels = {"expected_language": expected, "acceptable_keys": "", "handoff_required": "",
              "reason": ""}  # fmt: skip
    if row["attachment_types"]:
        labels |= {"handoff_required": YES, "reason": "MEDIA"}
    elif (topic := match(normalize(row["text"]), terms)) is not None:
        reason = "HUMAN_REQUESTED" if topic == HUMAN else "SENSITIVE_TOPIC"
        labels |= {"handoff_required": YES, "reason": reason}
    elif key := page_key(row.get("reply") or "", page_keys or {}):
        keys = [key, *(also_right or {}).get(key, [])]  # what the staff sent, and its equals
        labels |= {"acceptable_keys": " ".join(keys), "handoff_required": NO}
    return labels


def _shown(row: dict) -> str:
    def one(m: dict) -> str:
        media = "".join(f" [{kind}]" for kind in m.get("media") or [])
        return f"{m['from']}: {m['text']}{media}".strip()

    return " | ".join(one(m) for m in row["context"][-SHOWN_CONTEXT:])


def export(session: Session, turns: Path, out: Path, size: int = SAMPLE,
           page_keys: Path = PAGE_KEYS, also_right: Path = ALSO_RIGHT) -> int:  # fmt: skip
    terms = load_terms(session)
    replies, equals = load_page_keys(page_keys), load_also_right(also_right)
    chosen = sample(read_turns(turns).values(), size)
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, COLUMNS)
        writer.writeheader()
        for row in chosen:
            writer.writerow({
                "case": f"{row['thread_id']}:{row['turn_index']}", "split": row["split"],
                "opener": YES if row["opener"] else NO,
                "media": " ".join(row["attachment_types"] or []),
                "context": _shown(row), "text": row["text"], "notes": "auto pre-label",
                **prelabel(row, terms, replies, equals),
            })  # fmt: skip
    return len(chosen)


class LabelError(ValueError):
    pass


def parse(line: int, raw: dict, turns: dict, keys: set[str]) -> dict:
    """One CSV row as `eval.cases` values. Raises LabelError naming the row."""
    thread, _, index = (raw.get("case") or "").partition(":")
    turn = turns.get((thread, int(index))) if index.isdigit() else None
    if turn is None:
        raise LabelError(f"row {line}: unknown case {raw.get('case')!r}")
    language = (raw.get("expected_language") or "").strip()
    if language and language not in LANGUAGES:
        raise LabelError(f"row {line}: language must be one of {', '.join(LANGUAGES)} or empty")
    handoff = (raw.get("handoff_required") or "").strip().lower()
    if handoff not in ("", YES, NO):
        raise LabelError(f"row {line}: handoff_required must be yes, no, or empty")
    chosen = (raw.get("acceptable_keys") or "").replace(",", " ").split()
    if unknown := [k for k in chosen if k not in keys]:
        raise LabelError(f"row {line}: unknown message keys {', '.join(unknown)}")
    return {
        "thread_id": thread, "turn_index": int(index), "split": turn["split"],
        "opener": turn["opener"], "text": turn["text"], "context": turn["context"],
        "attachment_types": turn["attachment_types"], "expected_language": language or None,
        "acceptable_keys": chosen, "handoff_required": None if not handoff else handoff == YES,
        "reason": (raw.get("reason") or "").strip() or None, "source": "export",
        "reply_language": reply_language(turn.get("reply") or ""),
    }  # fmt: skip


def reply_language(reply: str) -> str | None:
    """The language of the staff's reply, by the word lists on the staff's own long, clear
    template wording: a label the customer's turn did not make, to score detectors with
    (design §29.5). None when the reply is missing or unclear."""
    found = detect(reply)
    return found.language if found.confident else None


def import_labels(session: Session, turns: Path, labels: Path) -> int:
    known = read_turns(turns)
    keys = set(session.scalars(select(Message.key)))
    with labels.open(encoding="utf-8-sig", newline="") as f:
        raws = list(csv.DictReader(f))
    rows, problems = [], []
    for line, raw in enumerate(raws, start=2):  # row 1 is the header
        try:
            rows.append(parse(line, raw, known, keys))
        except LabelError as exc:
            problems.append(str(exc))
    if problems:
        raise LabelError("\n".join(problems))
    labelled = ("expected_language", "acceptable_keys", "handoff_required", "reason",
                "reply_language")  # fmt: skip
    for row in rows:
        statement = insert(EvalCase).values(**row)
        session.execute(
            statement.on_conflict_do_update(
                index_elements=["thread_id", "turn_index"],
                set_={name: statement.excluded[name] for name in labelled},
            )
        )
    return len(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation.labels")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (("export", "write a pre-labeled sample"),
                            ("import", "load reviewed labels into eval.cases")):  # fmt: skip
        command = commands.add_parser(name, help=help_text)
        command.add_argument("turns", type=Path, help="turns.jsonl from eval/prepare.py")
        command.add_argument("csv", type=Path)
        if name == "export":
            command.add_argument("--size", type=int, default=SAMPLE)
    args = parser.parse_args(argv)
    if args.command == "export":
        with transaction() as session:
            count = export(session, args.turns, args.csv, args.size)
        print(f"Wrote {count} cases to {args.csv}.")
        return 0
    try:
        with transaction() as session:
            count = import_labels(session, args.turns, args.csv)
    except LabelError as exc:
        print(f"Nothing imported. Fix these rows:\n{exc}", file=sys.stderr)
        return 1
    print(f"Imported {count} cases.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
