"""Run the real routing code over evaluation cases (plan S17.3, design §20, EVAL-02).

    python -m app.evaluation.run_eval --route rules [--split heldout] [--limit 100]
    python -m app.evaluation.run_eval --route rules+model --model <gateway model id>
    ... [--translate]      translate each model turn to English first (design §28.6)
    ... [--page PAGE_ID]   the Page whose messages and languages are used (default: the
                           oldest connected Page)

Each case is staged as a throwaway conversation (its earlier turns, then the turn itself)
inside a transaction that is always rolled back, and `decide` runs on it in evaluation mode
(`act` too, after a model answer). The live budget pause and ledger do not apply, and no
job, label, or send leaves the transaction, so live tables keep nothing: only `eval.runs`
and `eval.results` are written. Model calls use AI_GATEWAY_KEY_EVAL, whose Gateway budget
is separate from the live one (BUD-07); the cost comes from the Gateway's usage answer.

In the export, staff typed the Page's replies, so nothing says which predefined message a
reply was. `--page-keys` (default eval/page_keys.yaml) maps the Page's usual wording to a
key: the last Page reply in a case's context that matches becomes the conversation's last
message, so context triggers can fire as they would live.
"""

import argparse
import os
import sys
import time
import uuid
from datetime import timedelta
from pathlib import Path

import yaml
from sqlalchemy import func, select

from app.config import get_settings
from app.db.models.conversations import Conversation, Event
from app.db.models.decisions import Decision, OutboundMessage
from app.db.models.eval import EvalCase, EvalResult, EvalRun
from app.db.models.messages import Message
from app.db.session import SessionLocal, get_engine, transaction
from app.jobs.locks import conversation_lock
from app.pages import oldest_page
from app.routing import model_client
from app.routing.decide import EVALUATION_MODES, ModelCall, act, decide, run_model
from app.routing.language import detect, resolve
from app.routing.translate import total_cost

ROUTES = tuple(EVALUATION_MODES)
STOPS_RUN = "budget_rejected"  # the evaluation key's Gateway budget is spent
PAGE_KEYS = Path("eval/page_keys.yaml")
HANDOFF = "HANDOFF"


def load_page_keys(path: Path | None) -> dict[str, list[str]]:
    if path is None or not path.exists():
        return {}
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {key: [p.lower() for p in phrases] for key, phrases in doc.items()}


def page_key(text: str, page_keys: dict[str, list[str]]) -> str | None:
    lowered = text.lower()
    return next((k for k, ps in page_keys.items() if any(p in lowered for p in ps)), None)


def default_page(session) -> str:
    """The oldest connected Page."""
    page_id = oldest_page(session)
    if page_id is None:
        raise ValueError("no connected Page: add one in the dashboard first")
    return page_id


def stage(session, case: EvalCase, page_id: str,
          page_keys: dict[str, list[str]] | None = None) -> Event:  # fmt: skip
    """The case as live rows on the Page: a conversation that remembers the language of its
    earlier customer turns, those turns, the Page's replies, and the turn to decide (now)."""
    conv = Conversation(page_id=page_id, psid=f"case-{case.id}-{uuid.uuid4().hex[:8]}", revision=1)
    for earlier in case.context:
        if earlier["from"] == "customer":
            resolution = resolve(detect(earlier["text"]), conv)
            if resolution.remember:
                conv.language, conv.language_reason = resolution.language, "detected"
    session.add(conv)
    session.flush()
    conversation_lock(session, conv.id, wait=True)  # handoffs require it
    now = session.scalar(select(func.now()))
    count = len(case.context)
    for i, earlier in enumerate(case.context):
        customer = earlier["from"] == "customer"
        media = earlier.get("media") or None
        kind = ("attachment" if media else "text") if customer else "echo_staff"
        at = now - timedelta(seconds=count - i)
        earlier_event = Event(
            page_id=page_id, source_key=str(uuid.uuid4()), conversation_id=conv.id, kind=kind,
            direction="in" if customer else "out", meta_ts=at,
            text=earlier["text"] or None, attachment_types=media if customer else None,
        )  # fmt: skip
        session.add(earlier_event)
        key = None if customer else page_key(earlier["text"], page_keys or {})
        message_id = (
            session.scalar(
                select(Message.id).where(
                    Message.page_id == page_id, Message.key == key, Message.status == "enabled"
                )
            )  # fmt: skip
            if key
            else None
        )
        if message_id is not None:
            # A Page reply that is one of the messages counts as the bot's send, so the model
            # sees it as a bot turn, as it would live (S21: it repeated the opening answer).
            session.flush()
            decision = Decision(
                conversation_id=conv.id, trigger_event_id=earlier_event.id, revision=1,
                path="rule", status="sent", message_id=message_id,
            )  # fmt: skip
            session.add(decision)
            session.flush()
            session.add(OutboundMessage(
                decision_id=decision.id, conversation_id=conv.id, message_id=message_id,
                status="sent", accepted_at=at,
            ))  # fmt: skip
            conv.last_bot_message_id, conv.last_bot_sent_at = message_id, at
    event = Event(
        page_id=page_id, source_key=str(uuid.uuid4()), conversation_id=conv.id,
        kind="attachment" if case.attachment_types else "text", direction="in", meta_ts=now,
        text=case.text or None, attachment_types=case.attachment_types, actionable=True,
        revision=1,
    )  # fmt: skip
    conv.last_inbound_at = now
    session.add(event)
    session.flush()
    return event


def evaluate(case: EvalCase, route: str, page_id: str,
             page_keys: dict[str, list[str]] | None = None,
             translate: bool = False) -> dict:  # fmt: skip
    """One case through the route on the Page. Nothing it does to live tables is kept."""
    with SessionLocal(bind=get_engine()) as session:
        try:
            event = stage(session, case, page_id, page_keys)
            started = time.monotonic()
            outcome = decide(session, event.id, evaluation=route, translate=translate)
            cost = suitability = probability = failure = None
            if isinstance(outcome, ModelCall):
                result, translate_cost = run_model(outcome, "eval")  # translates if asked
                cost, suitability, probability = (
                    total_cost(result.cost_micro, translate_cost),
                    result.suitability,
                    result.probability,
                )
                act(session, outcome.decision_id, result, evaluation=True)
                failure = None if result.status == "ok" else f"model_{result.status}"
            latency_ms = round((time.monotonic() - started) * 1000)
            decision = session.scalars(
                select(Decision).where(Decision.trigger_event_id == event.id)
            ).one()
            key = None
            if decision.status == "selected":
                key = session.scalar(select(Message.key).where(Message.id == decision.message_id))
            return {
                "path": decision.path, "language": decision.language, "choice": key or HANDOFF,
                # A failed model call is not the model's choice: the report counts it apart.
                "reason": failure or decision.handoff_reason, "suitability": suitability,
                "probability": probability, "latency_ms": latency_ms, "cost_micro": cost,
            }  # fmt: skip
        finally:
            session.rollback()


def run(route: str, split: str | None = None, limit: int | None = None,
        note: str | None = None, page_keys: Path | None = None,
        page_id: str | None = None, translate: bool = False) -> int:  # fmt: skip
    """Evaluate the cases (by id) on a Page and return the run id."""
    if route not in ROUTES:
        raise ValueError(f"route must be one of {', '.join(ROUTES)}")
    settings = get_settings()
    with_model = route == "rules+model"
    with transaction() as session:
        query = select(EvalCase).order_by(EvalCase.id).limit(limit)
        if split is not None:
            query = query.where(EvalCase.split == split)
        cases = list(session.scalars(query))
        session.expunge_all()
        page_id = page_id or default_page(session)
        run_row = EvalRun(
            route=route, page=page_id, model=settings.ai_model if with_model else None,
            price_version=settings.ai_price_version if with_model else None,
            note=note or (f"prompt {model_client.PROMPT_VERSION}" if with_model else None),
            translate=translate and with_model,
        )  # fmt: skip
        session.add(run_row)
        session.flush()
        run_id = run_row.id
    keys = load_page_keys(page_keys)
    stopped = None
    try:
        for case in cases:
            try:
                values = evaluate(case, route, page_id, keys, translate and with_model)
            except Exception as exc:  # one broken case is recorded, the run goes on
                values = {"path": None, "language": None, "choice": HANDOFF, "suitability": None,
                          "probability": None, "reason": f"eval_error:{type(exc).__name__}",
                          "latency_ms": None, "cost_micro": None}  # fmt: skip
            with transaction() as session:
                session.add(EvalResult(run_id=run_id, case_id=case.id, **values))
            if values["reason"] == f"model_{STOPS_RUN}":
                stopped = "stopped early: the evaluation key's Gateway budget is spent"
                break
    finally:
        with transaction() as session:
            run_row = session.get(EvalRun, run_id)
            run_row.finished_at = func.now()
            if stopped:
                run_row.note = f"{run_row.note or ''} ({stopped})".strip()
    if stopped:
        print(f"Run {run_id} {stopped}.", file=sys.stderr)
    return run_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation.run_eval")
    parser.add_argument("--route", choices=ROUTES, required=True)
    parser.add_argument("--model", help="Gateway model id; default AI_MODEL")
    parser.add_argument("--split", choices=("tune", "heldout"))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--note")
    parser.add_argument("--page-keys", type=Path, default=PAGE_KEYS)
    parser.add_argument("--page", help="Page ID; default the oldest connected Page")
    parser.add_argument(
        "--translate",
        action="store_true",
        help="translate every model turn to English first (design §28.6)",
    )
    args = parser.parse_args(argv)
    if args.model:
        os.environ["AI_MODEL"] = args.model
        get_settings.cache_clear()
    run_id = run(args.route, args.split, args.limit, args.note, args.page_keys, args.page,
                 args.translate)  # fmt: skip
    print(f"Run {run_id} done. Report: python -m app.evaluation.report {run_id}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
