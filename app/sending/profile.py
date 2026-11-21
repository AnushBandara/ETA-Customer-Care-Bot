"""Customer first names from the Graph profile (design §11.3, MSG-07, NAME-02).

A lookup never blocks a reply: it takes at most 2 seconds, and on any failure the reply
uses the no-name version. A failed lookup is not tried again for 30 days. The name stays
in the database: never log it, and never send it to the model.
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import httpx
from sqlalchemy import func, select, update

from app.db.models.conversations import Conversation
from app.db.models.jobs import Job
from app.db.session import transaction
from app.jobs.celery_app import app
from app.jobs.claims import complete, create_job
from app.jobs.tasks import HANDLERS, publish_after_commit
from app.meta import errors
from app.meta import graph as meta_graph

log = logging.getLogger(__name__)

REFRESH_AFTER = timedelta(days=30)
ACTIVE_WITHIN = timedelta(days=30)  # refresh only customers who wrote recently
REFRESH_BATCH = 1000
# Lookups run here so the caller can stop waiting; a late one finishes in the background.
LOOKUPS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="profile")


def fetch_first_name(conversation_id: int, page_id: str, psid: str) -> bool:
    """One profile call, outside any transaction, then store the result. True if a name
    came back. Otherwise only the time is stored, so the name is not asked for again for
    30 days, and a name stored earlier is kept."""
    response = lookup(page_id, psid)
    outcome = errors.classify(response)
    values = {"first_name_at": func.now()}
    if outcome.kind == errors.OK:
        try:
            name = response.json().get("first_name")
        except (ValueError, AttributeError):
            name = None
        if isinstance(name, str) and name:
            values["first_name"] = name
    else:
        log.info("profile %s: lookup failed (%s)", conversation_id, outcome.reason)
    with transaction() as session:
        session.execute(
            update(Conversation).where(Conversation.id == conversation_id).values(**values)
        )
    return values.get("first_name") is not None


def lookup(page_id: str, psid: str) -> httpx.Response | Exception:
    """The profile call, given at most PROFILE_TIMEOUT in total. httpx applies its timeout
    to each phase (connect, write, each read), so a slow server could take longer."""
    future = LOOKUPS.submit(lambda: meta_graph.graph(page_id).get_first_name(psid))
    try:
        return future.result(timeout=meta_graph.PROFILE_TIMEOUT)
    except TimeoutError:
        return httpx.ReadTimeout("no profile within the limit")
    except Exception as exc:  # any failure only means: no name this time
        return exc


def due_for_lookup(first_name_at, now) -> bool:
    return first_name_at is None or now - first_name_at >= REFRESH_AFTER


def handle_profile_fetch(job: Job) -> None:
    with transaction() as session:
        row = session.execute(
            select(
                Conversation.page_id, Conversation.psid, Conversation.first_name_at, func.now()
            ).where(Conversation.id == job.conversation_id)
        ).one_or_none()
    if row is not None and due_for_lookup(row.first_name_at, row[3]):
        fetch_first_name(job.conversation_id, row.page_id, row.psid)
    with transaction() as session:
        complete(session, job)


HANDLERS["profile_fetch"] = handle_profile_fetch


@app.task(ignore_result=True)
def refresh_profiles() -> int:
    """Daily (design §8.6): queue a lookup for recent customers whose name is 30 days old."""
    with transaction() as session:
        ids = session.scalars(
            select(Conversation.id)
            .where(
                Conversation.first_name_at < func.now() - REFRESH_AFTER,
                Conversation.last_inbound_at > func.now() - ACTIVE_WITHIN,
            )
            .order_by(Conversation.first_name_at)
            .limit(REFRESH_BATCH)
        ).all()
        today = date.today().isoformat()
        for conversation_id in ids:
            key = f"profile:{conversation_id}:{today}"
            job_id = create_job(session, "profile_fetch", "profile", key, conversation_id)
            if job_id is not None:
                publish_after_commit(session, job_id, "profile")
    return len(ids)
