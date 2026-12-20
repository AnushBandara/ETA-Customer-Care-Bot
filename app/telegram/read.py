"""Mark a chat the bot answered as read in the Telegram app (design §32.7).

A chat handed to staff is never marked read, so it stays unread for staff on the business
account. The `tg_read` job is made with the sent mark; it skips when the account gave no right
to mark as read, when staff own the conversation, or when a newer customer message came after
the one answered (that one is unanswered and must stay unread). Failures retry for
GIVE_UP_AFTER, then stop quietly.
"""

import logging
from datetime import timedelta

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models.conversations import Conversation, Event
from app.db.models.decisions import Decision, OutboundMessage
from app.db.models.jobs import Job
from app.db.models.pages import TelegramConnection
from app.db.session import transaction
from app.jobs.claims import complete, create_job, retry_later
from app.jobs.tasks import HANDLERS, backoff, publish_after_commit
from app.meta import errors
from app.telegram import client as tg_client
from app.telegram import errors as tg_errors
from app.telegram.parse import is_telegram_page

log = logging.getLogger(__name__)

QUEUE = "labels"  # the account-side marks share the background worker's labels queue
GIVE_UP_AFTER = timedelta(minutes=10)


def queue_read(session: Session, outbound: OutboundMessage, page_id: str) -> None:
    """In the sent mark's transaction: queue the read for a Telegram Page's reply."""
    if not is_telegram_page(page_id):
        return
    key = f"tg_read:{outbound.id}"
    job_id = create_job(session, "tg_read", QUEUE, key, outbound.conversation_id, outbound.id)
    if job_id is not None:
        publish_after_commit(session, job_id, QUEUE)


def handle_tg_read(job: Job) -> None:
    with transaction() as session:
        target = _target(session, job.ref_id)
        if target is None:
            complete(session, job)
            return
    page_id, chat_id, message_id = target
    try:
        response = tg_client.client(page_id).read_message(chat_id, message_id)
        outcome = tg_errors.classify(response)
    except tg_client.NotReady as exc:
        outcome = exc.outcome
    except httpx.HTTPError as exc:
        outcome = tg_errors.classify(exc)
    with transaction() as session:
        young = session.scalar(select(func.now())) - job.created_at < GIVE_UP_AFTER
        if outcome.kind != errors.OK and young and outcome.kind != errors.AUTH:
            retry_later(session, job, backoff(job.attempts), outcome.reason)
            return
        complete(session, job)
    if outcome.kind != errors.OK:
        log.warning("tg_read for outbound %s gave up: %s", job.ref_id, outcome.reason)


HANDLERS["tg_read"] = handle_tg_read


def _target(session: Session, outbound_id: int | None) -> tuple[str, str, str] | None:
    """(Page, chat, customer message id) to mark read, or None when it must stay unread."""
    outbound = session.get(OutboundMessage, outbound_id or 0)
    if outbound is None:
        return None
    conv = session.get(Conversation, outbound.conversation_id)
    decision = session.get(Decision, outbound.decision_id)
    event = session.get(Event, decision.trigger_event_id)
    if conv.ownership != "bot" or decision.revision != conv.revision:
        return None  # staff own it, or a newer customer message waits for an answer
    if event.kind == "quick_reply" or not (event.mid or "").isdigit():
        return None  # a button tap is no message: there is nothing to mark
    rights = session.scalar(
        select(TelegramConnection.rights).where(
            TelegramConnection.page_id == conv.page_id, TelegramConnection.status == "approved"
        )
    )
    if not (isinstance(rights, dict) and rights.get("can_read_messages")):
        return None
    return conv.page_id, conv.psid, event.mid
