"""Spend ledger: cost bound, admission, settlement, and cap changes (design §15.1 to §15.3,
§26.6, BUD-01, BUD-03 to BUD-05, BUD-08). Money is integer micro-USD.

Each Page has its own period row. Every function that changes a period locks its row first,
so admissions from several workers never share the same headroom, and lock order is always
period, then attempt. Blockers that come from the shared key (a Gateway rejection, a missing
price) stop every Page.

Shadow attempts (purpose 'shadow') use the evaluation key, whose own Gateway budget is
their cap (BUD-07). They are recorded but never count against the live cap or blockers.
"""

import logging
import uuid
from math import ceil

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.budget.blockers import active_blocker, open_blocker, resolve_blocker
from app.budget.periods import at_cap, current_period, lock_period, spent
from app.config import get_settings
from app.db.models.budget import CapChange, ModelAttempt, ModelPrice
from app.db.settings import get_int_setting

log = logging.getLogger(__name__)

MARGIN_PERCENT = 125  # the bound covers billing up to 25% above the token limits (§15.1)
DEFAULT_MAX_INPUT_TOKENS = 3000  # S21: 16 candidates need about 1500 alone
DEFAULT_MAX_OUTPUT_TOKENS = 60
TRANSLATE_MAX_INPUT_TOKENS = 1500  # the customer turns of one context, with the prompt
TRANSLATE_MAX_OUTPUT_TOKENS = 800
# One redacted turn; Jev counts its question and choices as input (S27.1: about 430).
DETECT_MAX_INPUT_TOKENS = 600
DETECT_MAX_OUTPUT_TOKENS = 60  # Gemini pads its JSON: 20 cut answers off (S27.1)


def cost_bound(max_input_tokens: int, max_output_tokens: int, price: ModelPrice) -> int:
    """The most one call can cost, with the safety margin, rounded up (design §15.1)."""
    micro_millions = (
        max_input_tokens * price.input_per_mtok + max_output_tokens * price.output_per_mtok
    )
    return ceil(micro_millions * MARGIN_PERCENT / 100_000_000)


def usage_cost(tokens_in: int, tokens_out: int, price: ModelPrice) -> int:
    """An estimate from returned usage at the pinned price, rounded up (BUD-04)."""
    return ceil((tokens_in * price.input_per_mtok + tokens_out * price.output_per_mtok) / 1_000_000)


# Per task: the settings that name the model and its price row, and the token bounds with
# their defaults (design §15.2, §28.2, §29.4).
TASKS = {
    "select": ("ai_model", "ai_price_version",
               "model_max_input_tokens", DEFAULT_MAX_INPUT_TOKENS,
               "model_max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS),
    "translate": ("translate_model", "translate_price_version",
                  "translate_max_input_tokens", TRANSLATE_MAX_INPUT_TOKENS,
                  "translate_max_output_tokens", TRANSLATE_MAX_OUTPUT_TOKENS),
    "detect": ("detect_model", "detect_price_version",
               "detect_max_input_tokens", DETECT_MAX_INPUT_TOKENS,
               "detect_max_output_tokens", DETECT_MAX_OUTPUT_TOKENS),
}  # fmt: skip


def admit(
    session: Session, page_id: str, decision_id: int | None = None, purpose: str = "live",
    task: str = "select", event_id: int | None = None,
) -> ModelAttempt | None:  # fmt: skip
    """Reserve the cost bound for one model call against the Page's budget (design §15.2).
    None means no call: for `select` the turn goes to staff; for `translate` (§28.4) the
    model reads the original text; for `detect` (§29.3) the word lists answer. Commit before
    calling the model, so the reservation is durable.
    """
    live = purpose == "live"
    period = current_period(session, page_id, lock=live)
    settings = get_settings()
    model_field, version_field, in_key, in_default, out_key, out_default = TASKS[task]
    model, version = getattr(settings, model_field), getattr(settings, version_field)
    price = session.get(ModelPrice, version or "")
    if price is None or price.model != model:
        if live and task == "select":  # no conservative bound: pause for review (BUD-04)
            open_blocker(session, "LEDGER_DRIFT", "No price row for the configured model.")
        return None  # a translation or detection without a price row is simply not made
    bound = cost_bound(
        get_int_setting(session, in_key, in_default),
        get_int_setting(session, out_key, out_default),
        price,
    )
    if live:
        if active_blocker(session, page_id) is not None:
            return None
        if spent(period) + period.reserved_micro + bound > period.cap_micro:
            return None
        period.reserved_micro += bound
    attempt = ModelAttempt(
        request_id=uuid.uuid4(),
        period_id=period.id,
        decision_id=decision_id,
        purpose=purpose,
        task=task,
        event_id=event_id,
        model=price.model,
        price_version=price.price_version,
        reserved_micro=bound,
        state="reserved",
        # The call follows this commit at once, so admission time is the dispatch time.
        dispatched_at=session.scalar(select(func.now())),
    )
    session.add(attempt)
    session.flush()
    return attempt


def settle(
    session: Session,
    attempt_id: int,
    outcome: str,
    cost_micro: int | None = None,
    tokens_in: int | None = None,
    tokens_out: int | None = None,
) -> bool:
    """Record a model call's result (design §15.3). Returns False if it was already settled.

    A reported cost is confirmed; usage alone gives an estimate. With neither, or after a
    Gateway budget rejection, the attempt is uncertain and keeps its reservation until
    reconciliation (BUD-04). Late results update the attempt's own period (BUD-06).
    """
    period_id, purpose = session.execute(
        select(ModelAttempt.period_id, ModelAttempt.purpose).where(ModelAttempt.id == attempt_id)
    ).one()
    period = lock_period(session, period_id) if purpose == "live" else None
    attempt = session.scalars(
        select(ModelAttempt)
        .where(ModelAttempt.id == attempt_id, ModelAttempt.state == "reserved")
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if attempt is None:
        return False
    attempt.outcome, attempt.tokens_in, attempt.tokens_out = outcome, tokens_in, tokens_out
    if outcome == "budget_rejected":
        if period is not None:  # a shadow rejection is the evaluation key's own budget
            # The live key is shared, so every Page stops (BUD-08).
            open_blocker(session, "BUDGET", "The AI Gateway rejected a call for budget or credit.")
        cost = None
    elif cost_micro is not None:
        cost, attempt.cost_source = cost_micro, "confirmed"
    elif tokens_in is not None and tokens_out is not None:
        price = session.get(ModelPrice, attempt.price_version)
        cost, attempt.cost_source = usage_cost(tokens_in, tokens_out, price), "estimated"
    else:
        cost = None
    if cost is None:
        attempt.state = "uncertain"
        return True
    attempt.state, attempt.cost_micro = "settled", cost
    attempt.settled_at = session.scalar(select(func.now()))
    if period is not None:
        period.reserved_micro -= attempt.reserved_micro
        period.settled_micro += cost
        if at_cap(period) and period.period_end > attempt.settled_at:
            open_blocker(
                session, "BUDGET", "Spend reached the monthly cap.", page_id=period.page_id
            )
    return True


def set_cap(session: Session, page_id: str, new_micro: int, user_id: int) -> None:
    """Change the Page's cap for this month now, keeping spend so far (BUD-01). A cap of 0
    opens NO_CAP; a cap at or below spend latches BUDGET (BUD-05). Every change is recorded."""
    if new_micro < 0:
        raise ValueError("The cap cannot be negative.")
    period = current_period(session, page_id, lock=True)
    old = period.cap_micro
    if new_micro == old:
        return
    period.cap_micro = new_micro
    session.add(
        CapChange(period_id=period.id, old_micro=old, new_micro=new_micro, actor_id=user_id)
    )
    log.info("budget cap changed for period %s", period.id)
    if new_micro == 0:
        open_blocker(session, "NO_CAP", "The monthly cap was set to 0.", user_id, page_id)
        return
    session.flush()
    resolve_blocker(session, "NO_CAP", user_id, page_id)
    if new_micro <= spent(period):
        open_blocker(
            session, "BUDGET", "The cap was set at or below this month's spend.", user_id, page_id
        )
