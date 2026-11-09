"""Republish jobs whose Celery message was lost or whose claim expired (design §8.4).

Expired claims get the same 30-second republish throttle as pending jobs (design §24).
"""

from sqlalchemy import text

from app.db.session import transaction
from app.jobs.celery_app import app
from app.jobs.tasks import publish

SWEEP = text(
    """
    WITH due AS (
      SELECT id FROM jobs
      WHERE ((status = 'pending' AND due_at <= now())
             OR (status = 'claimed' AND claimed_until < now()))
        AND (enqueued_at IS NULL OR enqueued_at < now() - interval '30 seconds')
      ORDER BY due_at
      LIMIT 500
      FOR UPDATE SKIP LOCKED
    )
    UPDATE jobs SET enqueued_at = now() FROM due WHERE jobs.id = due.id
    RETURNING jobs.id, jobs.queue
    """
)


@app.task(ignore_result=True)
def sweep_jobs() -> int:
    with transaction() as session:
        due = session.execute(SWEEP).all()
    # Published after the commit. A duplicate publish is harmless: only one claim succeeds.
    for job_id, queue in due:
        publish(job_id, queue)
    return len(due)
