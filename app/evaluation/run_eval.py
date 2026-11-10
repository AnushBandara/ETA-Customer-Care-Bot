"""Run the real routing code over evaluation cases (plan S17.3, design §20, EVAL-02).

    python -m app.evaluation.run_eval --route rules [--split heldout] [--limit 100]
    python -m app.evaluation.run_eval --route rules+model --model <gateway model id>

Each case is staged as a throwaway conversation (its earlier turns, then the turn itself)
inside a transaction that is always rolled back, and `decide` runs on it in evaluation mode
(`act` too, after a model answer). The live budget pause and ledger do not apply, and no
job, label, or send leaves the transaction, so live tables keep nothing: only `eval.runs`
and `eval.results` are written. Model calls use AI_GATEWAY_KEY_EVAL, whose Gateway budget
is separate from the live one (BUD-07); the cost comes from the Gateway's usage answer.
"""

import argparse
import os
import sys
import time
import uuid
from datetime import timedelta

from sqlalchemy import func, select

from app.config import get_settings
from app.db.models.conversations import Conversation, Event
from app.db.models.decisions import Decision
from app.db.models.eval import EvalCase, EvalResult, EvalRun
from app.db.models.messages import Message
from app.db.session import SessionLocal, get_engine, transaction
from app.jobs.locks import conversation_lock
from app.routing import model_client
from app.routing.decide import EVALUATION_MODES, ModelCall, act, decide
from app.routing.language import detect, resolve

ROUTES = tuple(EVALUATION_MODES)
PAGE = "eval"
HANDOFF = "HANDOFF"


def stage(session, case: EvalCase) -> Event:
    """The case as live rows: a conversation that remembers the language of its earlier
    customer turns, those turns, the Page's replies, and the turn to decide (now)."""
    conv = Conversation(page_id=PAGE, psid=f"case-{case.id}-{uuid.uuid4().hex[:8]}", revision=1)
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
        session.add(Event(
            page_id=PAGE, source_key=str(uuid.uuid4()), conversation_id=conv.id, kind=kind,
            direction="in" if customer else "out", meta_ts=now - timedelta(seconds=count - i),
            text=earlier["text"] or None, attachment_types=media if customer else None,
        ))  # fmt: skip
    event = Event(
        page_id=PAGE, source_key=str(uuid.uuid4()), conversation_id=conv.id,
        kind="attachment" if case.attachment_types else "text", direction="in", meta_ts=now,
        text=case.text or None, attachment_types=case.attachment_types, actionable=True,
        revision=1,
    )  # fmt: skip
    conv.last_inbound_at = now
    session.add(event)
    session.flush()
    return event


def evaluate(case: EvalCase, route: str) -> dict:
    """One case through the route. Nothing it does to live tables is kept."""
    with SessionLocal(bind=get_engine()) as session:
        try:
            event = stage(session, case)
            started = time.monotonic()
            outcome = decide(session, event.id, evaluation=route)
            cost = suitability = None
            if isinstance(outcome, ModelCall):
                result = model_client.select(
                    outcome.content, outcome.keys, "eval", outcome.request_id, outcome.max_tokens
                )
                cost, suitability = result.cost_micro, result.suitability
                act(session, outcome.decision_id, result, evaluation=True)
            latency_ms = round((time.monotonic() - started) * 1000)
            decision = session.scalars(
                select(Decision).where(Decision.trigger_event_id == event.id)
            ).one()
            key = None
            if decision.status == "selected":
                key = session.scalar(select(Message.key).where(Message.id == decision.message_id))
            return {
                "path": decision.path, "language": decision.language, "choice": key or HANDOFF,
                "reason": decision.handoff_reason, "suitability": suitability,
                "latency_ms": latency_ms, "cost_micro": cost,
            }  # fmt: skip
        finally:
            session.rollback()


def run(route: str, split: str | None = None, limit: int | None = None,
        note: str | None = None) -> int:  # fmt: skip
    """Evaluate the cases (by id) and return the run id."""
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
        run_row = EvalRun(
            route=route, model=settings.ai_model if with_model else None,
            price_version=settings.ai_price_version if with_model else None,
            note=note or (f"prompt {model_client.PROMPT_VERSION}" if with_model else None),
        )  # fmt: skip
        session.add(run_row)
        session.flush()
        run_id = run_row.id
    for case in cases:
        values = evaluate(case, route)
        with transaction() as session:
            session.add(EvalResult(run_id=run_id, case_id=case.id, **values))
    with transaction() as session:
        session.get(EvalRun, run_id).finished_at = func.now()
    return run_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation.run_eval")
    parser.add_argument("--route", choices=ROUTES, required=True)
    parser.add_argument("--model", help="Gateway model id; default AI_MODEL")
    parser.add_argument("--split", choices=("tune", "heldout"))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--note")
    args = parser.parse_args(argv)
    if args.model:
        os.environ["AI_MODEL"] = args.model
        get_settings.cache_clear()
    run_id = run(args.route, args.split, args.limit, args.note)
    print(f"Run {run_id} done. Report: python -m app.evaluation.report {run_id}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
