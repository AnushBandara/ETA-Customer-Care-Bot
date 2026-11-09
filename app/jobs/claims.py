"""Durable job rows: create, claim, and finish (design §8.1, §8.2).

A job is claimed with one conditional UPDATE, so a duplicate delivery does nothing.
complete, retry_later, and fail run in the caller's session, so a handler's work and its
job state commit together. They apply only while this worker still holds the claim: the
`attempts` value from the claim works as a fencing token. If the claim expired and another
worker took the job, they raise ClaimLost and the caller's transaction rolls back.
"""

from collections.abc import Iterable
from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models.jobs import Job
from app.db.session import transaction

CLAIM_SECONDS = 90  # longer than task_time_limit (60 s), so a running task keeps its claim
MAX_ERROR_LENGTH = 500


class ClaimLost(Exception):
    """This worker's claim expired and another worker owns the job now."""


def create_job(
    session: Session,
    kind: str,
    queue: str,
    key: str,
    conversation_id: int | None = None,
    ref_id: int | None = None,
    due_at: datetime | None = None,
) -> int | None:
    """Insert a pending job. Returns its id, or None if the idempotency key already exists."""
    values = {
        "kind": kind,
        "queue": queue,
        "idempotency_key": key,
        "conversation_id": conversation_id,
        "ref_id": ref_id,
    }
    if due_at is not None:
        values["due_at"] = due_at
    statement = (
        insert(Job)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["idempotency_key"])
        .returning(Job.id)
    )
    return session.execute(statement).scalar()


def claim(job_id: int) -> Job | None:
    """Claim a due job that is pending or whose claim expired. None if not claimable."""
    with transaction() as session:
        return session.scalars(
            update(Job)
            .where(
                Job.id == job_id,
                Job.due_at <= func.now(),
                or_(
                    Job.status == "pending",
                    and_(Job.status == "claimed", Job.claimed_until < func.now()),
                ),
            )
            .values(
                status="claimed",
                claimed_until=func.now() + timedelta(seconds=CLAIM_SECONDS),
                attempts=Job.attempts + 1,
                updated_at=func.now(),
            )
            .returning(Job)
        ).one_or_none()


def _finish(session: Session, job: Job, **values) -> None:
    result = session.execute(
        update(Job)
        .where(Job.id == job.id, Job.status == "claimed", Job.attempts == job.attempts)
        .values(claimed_until=None, updated_at=func.now(), **values)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise ClaimLost(job.id)


def complete(session: Session, job: Job) -> None:
    _finish(session, job, status="done")


def retry_later(
    session: Session, job: Job, delay: float, err: str | None = None, *, counts: bool = True
) -> None:
    """Make the job due again after `delay` seconds, and publish it once the session commits.

    If that publish is lost, the sweeper republishes the job (design §8.2). counts=False gives
    the attempt back, for waits that are not failures, such as a busy conversation lock.
    """
    from app.jobs.tasks import publish_after_commit  # tasks imports this module

    _finish(
        session,
        job,
        status="pending",
        due_at=func.now() + timedelta(seconds=delay),
        enqueued_at=None,
        last_error=_short(err),
        **({} if counts else {"attempts": Job.attempts - 1}),
    )
    publish_after_commit(session, job.id, job.queue, delay)


def fail(session: Session, job: Job, err: str) -> None:
    _finish(session, job, status="failed", last_error=_short(err))


def cancel_jobs(session: Session, conversation_id: int, kinds: Iterable[str]) -> int:
    """Cancel a conversation's pending jobs of these kinds. Returns how many."""
    result = session.execute(
        update(Job)
        .where(
            Job.conversation_id == conversation_id,
            Job.kind.in_(list(kinds)),
            Job.status == "pending",
        )
        .values(status="cancelled", updated_at=func.now())
        .execution_options(synchronize_session=False)
    )
    return result.rowcount


def _short(err: str | None) -> str | None:
    return None if err is None else err[:MAX_ERROR_LENGTH]
