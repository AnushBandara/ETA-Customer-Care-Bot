"""The real Celery app plus a test handler, for worker integration tests.

Run with `celery -A tests.support.jobs_app worker`. Only worker processes load this module:
loading it replaces the real handler for KIND. The handler serves kind "profile_fetch"
and records each run in test_job_runs, which tests/integration/test_jobs_worker.py creates.
`ref_id` picks the behaviour:

- QUICK: record a run and complete
- HOLD: like QUICK, but hold the conversation lock for HOLD_SECONDS
- HANG_FIRST: on the first attempt, record a start and hang (the test kills the worker)
"""

import time

from sqlalchemy import text

from app.db.session import transaction
from app.jobs.celery_app import app  # the app celery -A finds
from app.jobs.claims import complete, retry_later
from app.jobs.locks import conversation_lock
from app.jobs.tasks import HANDLERS
from tests.support.jobs_modes import HANG_FIRST, HOLD, HOLD_SECONDS, KIND

START = text(
    "INSERT INTO test_job_runs (job_id, attempt, started_at) "
    "VALUES (:j, :a, clock_timestamp()) RETURNING id"
)
FINISH = text("UPDATE test_job_runs SET finished_at = clock_timestamp() WHERE id = :id")


def handle(job) -> None:
    if job.ref_id == HANG_FIRST and job.attempts == 1:
        with transaction() as session:
            session.execute(START, {"j": job.id, "a": job.attempts})
        time.sleep(3600)
    with transaction() as session:
        if job.conversation_id and not conversation_lock(session, job.conversation_id):
            retry_later(session, job, 0.2, "lock busy", counts=False)
            return
        run_id = session.execute(START, {"j": job.id, "a": job.attempts}).scalar()
        if job.ref_id == HOLD:
            time.sleep(HOLD_SECONDS)
        session.execute(FINISH, {"id": run_id})
        complete(session, job)


# Load the real handler modules first, so this test handler replaces the real one for KIND
# and stays: a module is executed only once per process.
app.loader.import_default_modules()
HANDLERS[KIND] = handle
# Pool children import `include` modules. With the spawn start method (macOS) they would not
# import this module otherwise, and the handler would be missing.
if __name__ not in app.conf.include:
    app.conf.include = [*app.conf.include, __name__]
