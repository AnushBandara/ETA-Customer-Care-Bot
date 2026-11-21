"""Shadow mode: what the model would have done, for staff to review (design §10.5, §12 step 5).

The live turn has already gone to staff with NO_MATCH. This task runs the model with the
evaluation key and writes only `eval.results` and its own ledger attempt. It never touches
conversations, labels, jobs, or outbound messages.
"""

import logging
import time

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.budget.ledger import (
    DEFAULT_MAX_INPUT_TOKENS,
    DEFAULT_MAX_OUTPUT_TOKENS,
    TRANSLATE_MAX_OUTPUT_TOKENS,
    admit,
    settle,
)
from app.config import get_settings
from app.db.models.budget import ModelAttempt
from app.db.models.conversations import Conversation, Event
from app.db.models.decisions import Decision
from app.db.models.eval import EvalResult, EvalRun
from app.db.models.pages import Page
from app.db.session import transaction
from app.db.settings import get_int_setting
from app.jobs.celery_app import app
from app.pages import prompt_languages
from app.routing import context, model_client, translate
from app.routing.acceptance import judge

log = logging.getLogger(__name__)

RUN_LOCK = {"a": 7302, "b": 1}  # advisory lock key: one shadow run is created at a time


def enqueue(decision_id: int) -> None:
    """Best effort: a lost shadow evaluation only means one fewer example to review."""
    try:
        shadow_select.apply_async((decision_id,), queue="maintenance")
    except Exception as exc:
        log.warning("shadow %s: not queued (%s)", decision_id, type(exc).__name__)


def current_run(session: Session, page_id: str) -> int:
    """The Page's open shadow run for this model, price, and prompt, created if missing."""
    settings = get_settings()
    note = f"prompt {model_client.PROMPT_VERSION}"
    session.execute(text("SELECT pg_advisory_xact_lock(:a, :b)"), RUN_LOCK)
    run_id = session.scalar(
        select(EvalRun.id)
        .where(
            EvalRun.route == "shadow",
            EvalRun.page == page_id,
            EvalRun.finished_at.is_(None),
            EvalRun.model == settings.ai_model,
            EvalRun.price_version == settings.ai_price_version,
            EvalRun.note == note,
        )
        .order_by(EvalRun.id.desc())
        .limit(1)
    )
    if run_id is None:
        run = EvalRun(
            route="shadow",
            page=page_id,
            model=settings.ai_model,
            price_version=settings.ai_price_version,
            note=note,
        )
        session.add(run)
        session.flush()
        run_id = run.id
    return run_id


# At most once: a redelivery would pay for a second call and add a duplicate result.
@app.task(ignore_result=True, acks_late=False, reject_on_worker_lost=False)
def shadow_select(decision_id: int) -> str:
    with transaction() as session:
        decision = session.get(Decision, decision_id)
        event = session.get(Event, decision.trigger_event_id)
        conv = session.get(Conversation, decision.conversation_id)
        page = session.get(Page, conv.page_id)
        page_id, allowed = page.id, tuple(page.languages)  # what it would do if switched on
        languages = prompt_languages(session, page)
        found = context.candidates(session, page_id)
        content = context.build(session, conv, event, found, languages)
        if not found or content is None:
            return "skipped"
        attempt = admit(session, page_id, purpose="shadow")
        if attempt is None:
            return "no_price"
        attempt_id, request_id = attempt.id, attempt.request_id
        run_id = current_run(session, page_id)
        max_tokens = get_int_setting(session, "model_max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS)
        rule_language, rule_reason = decision.language, decision.language_reason
        translation = None
        if rule_language is not None and rule_language in (page.translate_languages or ()):
            translation = admit(session, page_id, purpose="shadow", task="translate")
        translation = (translation.id, translation.request_id) if translation else None
        limit = get_int_setting(session, "model_max_input_tokens", DEFAULT_MAX_INPUT_TOKENS)
        translate_tokens = get_int_setting(
            session, "translate_max_output_tokens", TRANSLATE_MAX_OUTPUT_TOKENS
        )
    keys = [c.key for c in found]
    started = time.monotonic()
    if translation is not None:  # the switch is on for this language (§28.6)
        english = translate.translate(
            translate.customer_texts(content), "shadow", translation[1], translate_tokens
        )
        with transaction() as session:
            settle(
                session, translation[0], english.attempt_outcome, english.cost_micro,
                english.tokens_in, english.tokens_out,
            )  # fmt: skip
        if english.status == "ok":
            swapped = context.fit(
                translate.swap(content, english.translations), keys, languages, limit
            )
            content = swapped or content
    result = model_client.select(content, keys, "shadow", request_id, max_tokens, languages)
    latency_ms = round((time.monotonic() - started) * 1000)
    with transaction() as session:
        settle(
            session, attempt_id, result.attempt_outcome,
            result.cost_micro, result.tokens_in, result.tokens_out,
        )  # fmt: skip
        verdict = judge(session, result, rule_language, rule_reason, page_id, allowed)
        session.add(
            EvalResult(
                run_id=run_id,
                decision_id=decision_id,
                path="model" if verdict.reason is None else "handoff",
                language=verdict.language or result.language,
                choice=result.choice,
                suitability=result.suitability,
                probability=result.probability,
                reason=verdict.reason,
                latency_ms=latency_ms,
                cost_micro=session.scalar(
                    select(ModelAttempt.cost_micro).where(ModelAttempt.id == attempt_id)
                ),
            )
        )
    return verdict.reason or "would_send"
