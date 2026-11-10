"""The one job task, the handler registry, and publishing (design §8.1).

Later stages register handlers: HANDLERS["decide"] = handle_decide. A handler gets the
claimed Job and finishes it with complete(), retry_later(), or fail() (app/jobs/claims.py).
"""

import logging
from collections.abc import Callable

from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from app.db.models.jobs import Job
from app.db.session import transaction
from app.jobs.celery_app import app
from app.jobs.claims import ClaimLost, claim, fail, retry_later

log = logging.getLogger(__name__)

HANDLERS: dict[str, Callable[[Job], None]] = {}
# Counted attempts: claims, minus lock waits (retry_later(counts=False)). After this many, an
# unexpected error fails the job, and so does one more claim, for example after a worker was
# killed each time. Handlers manage their own expected errors.
MAX_ATTEMPTS = 5


def backoff(attempts: int) -> float:
    return min(2.0**attempts, 300.0)


@app.task(bind=True, acks_late=True, reject_on_worker_lost=True, ignore_result=True)
def run_job(self, job_id: int) -> None:
    job = claim(job_id)
    if job is None:
        _republish_if_early(job_id)  # done, claimed by another worker, or not due yet
        return
    handler = HANDLERS.get(job.kind)
    try:
        if handler is None or job.attempts > MAX_ATTEMPTS:
            reason = "too many attempts" if handler else f"no handler for kind {job.kind}"
            with transaction() as session:
                fail(session, job, reason)
            return
        handler(job)
    except ClaimLost:
        log.warning("job %s: claim lost, work rolled back", job.id)
    except Exception as exc:
        # Only the exception type is kept: messages (for example database errors with their
        # parameters) can contain customer text. Celery's own retry is never used; retries
        # go back through claim, so every gate runs again (design §8.3).
        err = type(exc).__name__
        log.warning("job %s: %s on attempt %s", job.id, err, job.attempts)
        _after_error(job, err)


def _republish_if_early(job_id: int) -> None:
    """A pending job that arrived before it was due goes back with the time left, instead
    of waiting for the 10-second sweep (found by the S18 load test)."""
    with transaction() as session:
        row = session.execute(
            select(Job.queue, func.extract("epoch", Job.due_at - func.now())).where(
                Job.id == job_id, Job.status == "pending", Job.due_at > func.now()
            )
        ).one_or_none()
    if row is not None:
        publish(job_id, row[0], float(row[1]))


def _after_error(job: Job, err: str) -> None:
    try:
        with transaction() as session:
            if job.attempts >= MAX_ATTEMPTS:
                fail(session, job, err)
            else:
                retry_later(session, job, backoff(job.attempts), err)
    except ClaimLost:
        log.warning("job %s: claim lost while recording an error", job.id)


def publish(job_id: int, queue: str, countdown: float = 0) -> bool:
    """Send the job id to its queue. Call only after the job row is committed.

    A failure is logged and ignored: the sweeper publishes the job later (design §8.4).
    """
    try:
        run_job.apply_async((job_id,), queue=queue, countdown=countdown or None)
    except Exception as exc:
        err = type(exc).__name__
        log.warning("job %s: publish failed (%s), the sweeper will retry", job_id, err)
        return False
    return True


_PENDING = "publish_after_commit"


def publish_after_commit(
    session: Session, job_id: int | None, queue: str, countdown: float = 0
) -> None:
    """Publish once the session's transaction commits. A rollback drops it. None (create_job
    found the key already taken) publishes nothing."""
    if job_id is not None:
        call_after_commit(session, publish, job_id, queue, countdown)


def call_after_commit(session: Session, fn: Callable[..., object], *args) -> None:
    """Call fn(*args) once the session's transaction commits. A rollback drops it."""
    if not event.contains(session, "after_commit", _publish_pending):
        event.listen(session, "after_commit", _publish_pending)
        event.listen(session, "after_rollback", _drop_pending)
    session.info.setdefault(_PENDING, []).append((fn, args))


def _publish_pending(session: Session) -> None:
    for fn, args in session.info.pop(_PENDING, []):
        fn(*args)


def _drop_pending(session: Session) -> None:
    session.info.pop(_PENDING, None)
