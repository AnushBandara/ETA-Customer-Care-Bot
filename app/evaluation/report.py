"""The evaluation report for one run (plan S17.4, design §20, EVAL-02, T11).

    python -m app.evaluation.report <run id> [--out eval/data/reports]

Writes `report-run<id>-<time>.html` and `.csv`: selection precision, coverage, wrong-language
rate, required-handoff recall, latency, and cost, for all cases, by expected language, and
for the opener versus the rest, each with its sample counts. Only labeled cases count where
a label is needed; unlabeled ones show in their own count. Aggregates only, no case text.

- coverage: sent / cases
- precision: sent and correct / sent and labeled (labeled: acceptable keys, or a handoff
  label). Sending when a handoff was required, or a key not in the list, is wrong.
- wrong language: sent in another language / sent with an expected language
- handoff recall: handed off / handoff required
"""

import argparse
import csv
import html
import math
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.eval import EvalCase, EvalResult, EvalRun
from app.db.session import transaction
from app.display import local
from app.evaluation.run_eval import HANDOFF

OUT = Path("eval/data/reports")
FIELDS = ("group", "cases", "labeled", "sent", "coverage", "precision", "precision_n",
          "wrong_language", "wrong_language_n", "handoff_recall", "handoff_required",
          "latency_p50_ms", "latency_p95_ms", "model_calls", "cost_unknown", "model_failures",
          "errors", "cost_usd")  # fmt: skip
RATES = {"coverage", "precision", "wrong_language", "handoff_recall"}


@dataclass(frozen=True)
class Row:
    """One result with its case's labels."""

    sent: bool
    path: str | None
    reason: str | None
    choice: str
    language: str | None
    expected_language: str | None
    acceptable_keys: list[str]
    handoff_required: bool | None
    opener: bool
    latency_ms: int | None
    cost_micro: int | None


def share(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def percentile(values: list[int], p: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p * len(ordered)) - 1)]  # nearest rank


def metrics(name: str, rows: list[Row]) -> dict:
    sent = [r for r in rows if r.sent]
    labeled = [r for r in rows if r.acceptable_keys or r.handoff_required is not None]
    judged = [r for r in sent if r.acceptable_keys or r.handoff_required is not None]
    correct = [
        r for r in judged if r.handoff_required is not True and r.choice in r.acceptable_keys
    ]
    with_language = [r for r in sent if r.expected_language]
    wrong = [r for r in with_language if r.language != r.expected_language]
    required = [r for r in rows if r.handoff_required]
    latencies = [r.latency_ms for r in rows if r.latency_ms is not None]
    model = [r for r in rows if r.path == "model"]
    costs = [r.cost_micro for r in model if r.cost_micro is not None]
    return {
        "group": name, "cases": len(rows), "labeled": len(labeled), "sent": len(sent),
        "coverage": share(len(sent), len(rows)),
        "precision": share(len(correct), len(judged)), "precision_n": len(judged),
        "wrong_language": share(len(wrong), len(with_language)),
        "wrong_language_n": len(with_language),
        "handoff_recall": share(sum(not r.sent for r in required), len(required)),
        "handoff_required": len(required),
        "latency_p50_ms": percentile(latencies, 0.5), "latency_p95_ms": percentile(latencies, 0.95),
        "model_calls": len(model), "cost_unknown": len(model) - len(costs),
        "model_failures": sum(bool(r.reason and r.reason.startswith("model_")) for r in model),
        "errors": sum(bool(r.reason and r.reason.startswith("eval_error")) for r in rows),
        "cost_usd": sum(costs) / 1_000_000,
    }  # fmt: skip


def groups(rows: list[Row]) -> Iterable[tuple[str, list[Row]]]:
    yield "all", rows
    for language in ("si", "si-Latn", "en", None):
        yield (
            f"language {language or 'unlabeled'}",
            [r for r in rows if r.expected_language == language],
        )
    yield "opener", [r for r in rows if r.opener]
    yield "other than opener", [r for r in rows if not r.opener]


def load(session: Session, run_id: int) -> tuple[EvalRun, list[Row]]:
    run = session.get(EvalRun, run_id)
    if run is None:
        raise LookupError(f"no run {run_id}")
    found = session.execute(
        select(EvalResult, EvalCase)
        .join(EvalCase, EvalCase.id == EvalResult.case_id)
        .where(EvalResult.run_id == run_id)
        .order_by(EvalResult.id)
    ).all()
    rows = [
        Row(
            sent=result.choice != HANDOFF, path=result.path, reason=result.reason,
            choice=result.choice, language=result.language,
            expected_language=case.expected_language, acceptable_keys=case.acceptable_keys,
            handoff_required=case.handoff_required, opener=case.opener,
            latency_ms=result.latency_ms, cost_micro=result.cost_micro,
        )
        for result, case in found
    ]  # fmt: skip
    return run, rows


def shown(field: str, value) -> str:
    if value is None:
        return "—"
    if field in RATES:
        return f"{value:.1%}"
    if field == "cost_usd":
        return f"${value:.6f}"
    return str(value)


def write(run: EvalRun, table: list[dict], out: Path, now: datetime) -> tuple[Path, Path]:
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"report-run{run.id}-{now:%Y%m%dT%H%MZ}"
    csv_path, html_path = stem.with_suffix(".csv"), stem.with_suffix(".html")
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, FIELDS)
        writer.writeheader()
        writer.writerows(table)
    head = "".join(f"<th>{html.escape(f)}</th>" for f in FIELDS)
    body = "".join(
        "<tr>" + "".join(f"<td>{html.escape(shown(f, row[f]))}</td>" for f in FIELDS) + "</tr>"
        for row in table
    )
    about = (
        f"Run {run.id}: route {run.route}, model {run.model or '—'}, "
        f"price {run.price_version or '—'}, "
        f"{'translated to English first, ' if run.translate else ''}{run.note or 'no note'}. "
        f"Started {local(run.started_at)}, finished {local(run.finished_at)}. "
        f"Report {local(now)}."
    )
    html_path.write_text(
        "<!doctype html><meta charset='utf-8'><title>Evaluation run "
        f"{run.id}</title><style>body{{font:14px sans-serif;margin:24px}}"
        "table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px 8px;"
        "text-align:right}td:first-child,th:first-child{text-align:left}</style>"
        f"<h1>Evaluation run {run.id}</h1><p>{html.escape(about)}</p>"
        "<p>Precision and wrong language count labeled cases only; see the _n columns. "
        "Pre-labels that a person has not reviewed are not a fair score.</p>"
        f"<table><tr>{head}</tr>{body}</table>",
        encoding="utf-8",
    )
    return html_path, csv_path


def report(run_id: int, out: Path = OUT) -> tuple[Path, Path]:
    with transaction() as session:
        run, rows = load(session, run_id)
        session.expunge(run)
    table = [metrics(name, members) for name, members in groups(rows)]
    return write(run, table, out, datetime.now(UTC))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation.report")
    parser.add_argument("run_id", type=int)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    try:
        html_path, csv_path = report(args.run_id, args.out)
    except LookupError as exc:
        print(f"No report: {exc}", file=sys.stderr)
        return 1
    print(f"Wrote {html_path} and {csv_path}.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
