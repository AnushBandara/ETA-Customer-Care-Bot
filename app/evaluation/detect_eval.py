"""Score the language detectors on evaluation cases (plan S27.5, design §29.5, EVAL-02).

    python -m app.evaluation.detect_eval --detector words|ai_unsure|ai_always [--split tune]
        [--model ID --api decisions|chat] [--page PAGE_ID] [--limit N]
    python -m app.evaluation.detect_eval --report RUN_ID [RUN_ID ...]

Each case's customer text goes through the word lists and, where the detector says so, the
AI detector with AI_GATEWAY_KEY_EVAL (phase 0's rules, §29.3; nothing live is written). One
`eval.runs` row (route `detect`) and one `eval.results` row per case are written: `path` is
the detector, `choice` the word lists' answer, `language` the final answer (or unknown),
`reason` its source (words or ai, or ai_<status> when the AI failed and the word lists
answered), with `cost_micro` and `latency_ms`. Aggregates only, no case text.

The report gives, by the staff reply's language: accuracy against `reply_language` (a label
the customer's turn did not make; S27 found staff often answer Singlish in Sinhala letters
and the other way round, so it separates those two poorly); on turns the word lists were
sure of, how often the AI disagreed (Sinhala letters are a plain fact); and on unsure turns,
how many the AI named a language for.
"""

import argparse
import os
import statistics
import sys
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select

from app import pages
from app.budget.ledger import DETECT_MAX_OUTPUT_TOKENS
from app.config import get_settings
from app.db.models.eval import EvalCase, EvalResult, EvalRun
from app.db.models.pages import Page
from app.db.session import transaction
from app.db.settings import get_int_setting
from app.pages import detection_scripts, oldest_page, prompt_languages
from app.routing import detect
from app.routing.language import detect as detect_words
from app.routing.redact import redact

DETECTORS = tuple(pages.DETECTORS)
WORKERS = 4  # calls in flight at once; live sends one per turn, so keep it low


def score(text: str, detector: str, page_languages, scripts, languages, max_tokens: int,
          floor: float) -> dict:  # fmt: skip
    """One turn through phase 0's rules (§29.3), then the AI's answer or the word lists'."""
    local = detect_words(text, scripts)
    words = local.language if local.confident and local.language in page_languages else "unknown"
    if not detect.wants_ai(detector, local, page_languages):
        return {"language": words, "choice": words, "reason": "words", "latency_ms": 0,
                "cost_micro": 0}  # fmt: skip
    started = time.monotonic()
    result = detect.detect_language(
        redact(text).strip(), languages, "eval", uuid.uuid4(), max_tokens, floor
    )
    latency = int((time.monotonic() - started) * 1000)
    measured = {"choice": words, "latency_ms": latency, "cost_micro": result.cost_micro}
    if result.status == "ok":
        return {"language": result.language, "reason": "ai", **measured}
    return {"language": words, "reason": f"ai_{result.event_status}", **measured}


def run(detector: str, split: str | None = None, limit: int | None = None,
        page_id: str | None = None) -> int:  # fmt: skip
    """Score the text cases of a split on a Page's languages; return the run id."""
    if detector not in DETECTORS:
        raise ValueError(f"detector must be one of {', '.join(DETECTORS)}")
    settings = get_settings()
    ai = detector != "words"
    with transaction() as session:
        query = select(EvalCase.id, EvalCase.text).where(EvalCase.text != "")
        if split is not None:
            query = query.where(EvalCase.split == split)
        cases = session.execute(query.order_by(EvalCase.id).limit(limit)).all()
        page = session.get(Page, page_id or oldest_page(session) or "")
        if page is None:
            raise ValueError("no connected Page: add one in the dashboard first")
        scripts, languages = detection_scripts(session, page), prompt_languages(session, page)
        max_tokens = get_int_setting(session, "detect_max_output_tokens", DETECT_MAX_OUTPUT_TOKENS)
        floor = detect.min_probability(session)
        page_languages = list(page.languages)
        run_row = EvalRun(
            route="detect", page=page.id,
            model=settings.detect_model if ai else None,
            price_version=settings.detect_price_version if ai else None,
            note=f"detector {detector}" + (
                f", {settings.detect_api}, prompt {detect.PROMPT_VERSION}" if ai else ""
            ),
        )  # fmt: skip
        session.add(run_row)
        session.flush()
        run_id = run_row.id

    def one(case) -> dict:
        try:
            return score(case.text, detector, page_languages, scripts, languages, max_tokens,
                         floor)  # fmt: skip
        except Exception as exc:  # one broken case is recorded, the run goes on
            return {"language": None, "choice": None, "reason": f"eval_error:{type(exc).__name__}",
                    "latency_ms": None, "cost_micro": None}  # fmt: skip

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        values = list(pool.map(one, cases))
    with transaction() as session:
        for case, value in zip(cases, values, strict=True):
            session.add(EvalResult(run_id=run_id, case_id=case.id, path=detector, **value))
        session.get(EvalRun, run_id).finished_at = func.now()
    return run_id


def summary(session, run_id: int) -> dict:
    """A detect run's numbers, overall and by the staff reply's language: cases with a
    reply language, right, sent to the AI, failed AI calls, cost, and median AI time."""
    rows = session.execute(
        select(EvalResult.language, EvalResult.choice, EvalResult.reason, EvalResult.cost_micro,
               EvalResult.latency_ms, EvalCase.reply_language)
        .join(EvalCase, EvalCase.id == EvalResult.case_id)
        .where(EvalResult.run_id == run_id)
    ).all()  # fmt: skip
    groups: dict[str, list] = defaultdict(list)
    for row in rows:
        groups["all"].append(row)
        groups[row.reply_language or "no reply language"].append(row)
    out = {}
    for name, members in groups.items():
        scored = [r for r in members if r.reply_language]
        asked = [r for r in members if r.reason != "words"]
        latencies = [r.latency_ms for r in asked if r.latency_ms is not None]
        sure = [r for r in asked if r.choice not in (None, "unknown")]
        unsure = [r for r in asked if r.choice == "unknown"]
        out[name] = {
            "cases": len(members),
            "scored": len(scored),
            "right": sum(r.language == r.reply_language for r in scored),
            "asked": len(asked),
            "failed": sum((r.reason or "").startswith(("ai_", "eval_error")) for r in asked),
            "sure_asked": len(sure),
            "sure_disagreed": sum(r.reason == "ai" and r.language != r.choice for r in sure),
            "unsure_asked": len(unsure),
            "unsure_named": sum(r.reason == "ai" for r in unsure),
            "cost_micro": sum(r.cost_micro or 0 for r in members),
            "median_ms": int(statistics.median(latencies)) if latencies else None,
        }
    return out


def accuracy(numbers: dict) -> float | None:
    return numbers["right"] / numbers["scored"] if numbers.get("scored") else None


def latest(session, page_id: str) -> dict[str, dict]:
    """The latest finished detect run per detector on a Page, as {detector: overall numbers
    with the run's model}, for the Pages screen (§29.6)."""
    found = {}
    for detector in DETECTORS:
        run = session.execute(
            select(EvalRun.id, EvalRun.model)
            .where(EvalRun.route == "detect", EvalRun.page == page_id,
                   EvalRun.finished_at.is_not(None),
                   select(EvalResult.id).where(EvalResult.run_id == EvalRun.id,
                                               EvalResult.path == detector).exists())
            .order_by(EvalRun.id.desc())
            .limit(1)
        ).one_or_none()  # fmt: skip
        if run is not None:
            found[detector] = {**summary(session, run.id).get("all", {}), "model": run.model}
    return found


def report(run_ids: list[int]) -> str:
    """A plain-text comparison of detect runs, by the staff reply's language."""
    lines = []
    with transaction() as session:
        for run_id in run_ids:
            run = session.get(EvalRun, run_id)
            if run is None or run.route != "detect":
                raise ValueError(f"run {run_id} is not a detect run")
            lines.append(f"Run {run_id}: {run.note}" + (f", {run.model}" if run.model else ""))
            lines.append("  group                cases  right/scored        asked  failed"
                         "  sure: disagreed  unsure: named  cost      median AI time")  # fmt: skip
            numbers = sorted(summary(session, run_id).items(), key=lambda kv: kv[0] != "all")
            for name, n in numbers:
                share = accuracy(n)
                right = f"{n['right']}/{n['scored']}"
                if share is not None:
                    right += f" ({share:.1%})"
                median = f"{n['median_ms']} ms" if n["median_ms"] is not None else "-"
                cost = f"${n['cost_micro'] / 1e6:.4f}"
                disagreed = f"{n['sure_disagreed']}/{n['sure_asked']}"
                named = f"{n['unsure_named']}/{n['unsure_asked']}"
                lines.append(f"  {name:20} {n['cases']:5}  {right:18} {n['asked']:6} "
                             f"{n['failed']:6}  {disagreed:15}  {named:13}  {cost:9} "
                             f"{median}")  # fmt: skip
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation.detect_eval")
    parser.add_argument("--detector", choices=DETECTORS)
    parser.add_argument("--split", choices=("tune", "heldout"))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--page", help="Page ID; default the oldest connected Page")
    parser.add_argument("--model", help="Gateway model id; default DETECT_MODEL")
    parser.add_argument("--api", choices=("decisions", "chat"), help="default DETECT_API")
    parser.add_argument("--report", type=int, nargs="+", metavar="RUN_ID")
    args = parser.parse_args(argv)
    if args.report:
        print(report(args.report))
        return 0
    if args.detector is None:
        parser.error("--detector or --report is required")
    if args.model:
        os.environ["DETECT_MODEL"] = args.model
    if args.api:
        os.environ["DETECT_API"] = args.api
    get_settings.cache_clear()
    run_id = run(args.detector, args.split, args.limit, args.page)
    print(report([run_id]))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
