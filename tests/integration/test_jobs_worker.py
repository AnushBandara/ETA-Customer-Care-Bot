"""Jobs through real Celery workers on the test stack (plan S3.7).

Workers run `celery -A tests.support.jobs_app worker` as subprocesses. Each test starts its
own, so no other worker can take a job meant for the one under test.
"""

import os
import signal
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import pytest
from sqlalchemy import text

from app.db.session import get_engine, transaction
from app.jobs.celery_app import QUEUES, app
from app.jobs.claims import create_job
from app.jobs.sweeper import sweep_jobs
from app.jobs.tasks import publish
from tests.support.jobs_modes import HANG_FIRST, HOLD, KIND, QUICK

ROOT = Path(__file__).parents[2]


@contextmanager
def celery_worker(concurrency: int = 2):
    name = f"test-{uuid.uuid4().hex[:8]}@localhost"
    command = [
        sys.executable, "-m", "celery", "-A", "tests.support.jobs_app", "worker",
        "-Q", ",".join(QUEUES), "-c", str(concurrency), "-n", name,
        "--without-gossip", "--without-mingle", "--loglevel", "WARNING",
    ]  # fmt: skip
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    process = subprocess.Popen(command, cwd=ROOT, env=env, start_new_session=True)
    try:
        deadline = time.monotonic() + 30
        while not app.control.ping(destination=[name], timeout=0.5):
            assert process.poll() is None, "worker exited during startup"
            assert time.monotonic() < deadline, "worker did not start"
        yield process
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(5)


def sql(statement: str, **params):
    with get_engine().begin() as conn:
        return conn.execute(text(statement), params)


@pytest.fixture(autouse=True)
def clean():
    sql("CREATE TABLE IF NOT EXISTS test_job_runs (id serial PRIMARY KEY, job_id bigint, "
        "attempt int, started_at timestamptz, finished_at timestamptz)")  # fmt: skip
    sql("INSERT INTO pages (id, name) VALUES ('p-jobs', 'Jobs') ON CONFLICT DO NOTHING")
    yield
    sql("DELETE FROM jobs")
    sql("DELETE FROM conversations WHERE page_id = 'p-jobs'")
    sql("DELETE FROM pages WHERE id = 'p-jobs'")
    sql("DELETE FROM heartbeats WHERE component IN ('beat', 'worker')")
    sql("DROP TABLE test_job_runs")


@pytest.fixture
def worker():
    with celery_worker() as process:
        yield process


def new_job(mode: int = QUICK, conversation_id: int | None = None) -> int:
    with transaction() as session:
        return create_job(
            session, KIND, "profile", f"test:{uuid.uuid4()}", conversation_id, ref_id=mode
        )


def job_row(job_id: int):
    return sql("SELECT status, attempts FROM jobs WHERE id = :j", j=job_id).one()


def runs(job_id: int) -> list:
    return sql(
        "SELECT attempt, started_at, finished_at FROM test_job_runs WHERE job_id = :j "
        "ORDER BY started_at",
        j=job_id,
    ).all()


def wait_until(check, timeout: float = 20):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.1)


def wait_done(*job_ids: int) -> None:
    wait_until(lambda: all(job_row(j).status == "done" for j in job_ids))


def test_published_job_runs_once(worker):
    job_id = new_job()
    assert publish(job_id, "profile")
    wait_done(job_id)
    assert job_row(job_id).attempts == 1
    assert len(runs(job_id)) == 1


def test_two_publishes_run_the_job_once(worker):
    job_id = new_job()
    publish(job_id, "profile")
    publish(job_id, "profile")
    wait_done(job_id)
    time.sleep(1)  # time for the duplicate message to arrive and find nothing to claim
    assert job_row(job_id).attempts == 1
    assert len(runs(job_id)) == 1


def test_lost_message_runs_after_the_sweeper(worker):
    job_id = new_job()  # committed, but never published: as if Redis lost the message
    time.sleep(1)
    assert job_row(job_id).status == "pending"
    assert sweep_jobs() == 1
    wait_done(job_id)
    assert len(runs(job_id)) == 1


def test_one_conversation_never_runs_two_jobs_at_once(worker):
    conversation_id = sql(
        "INSERT INTO conversations (page_id, psid) VALUES ('p-jobs', 'u-lock') RETURNING id"
    ).scalar()
    job_ids = [new_job(HOLD, conversation_id) for _ in range(3)]
    for job_id in job_ids:
        publish(job_id, "profile")
    wait_done(*job_ids)
    intervals = sorted((r.started_at, r.finished_at) for j in job_ids for r in runs(j))
    assert len(intervals) == 3
    for (_, end), (next_start, _) in zip(intervals, intervals[1:], strict=False):
        assert end <= next_start, "two jobs held the conversation lock together"


def test_worker_records_its_heartbeat(worker):
    # Recorded by the worker's own timer at start, then every 30 s.
    wait_until(lambda: sql("SELECT count(*) FROM heartbeats WHERE component = 'worker'").scalar())
    instance = sql("SELECT instance FROM heartbeats WHERE component = 'worker'").scalar()
    assert instance.startswith("test-") and instance.endswith("@localhost")


def test_beat_records_its_own_heartbeat(tmp_path):
    sql("DELETE FROM heartbeats WHERE component = 'beat'")
    command = [
        sys.executable, "-m", "celery", "-A", "app.jobs.celery_app", "beat",
        "-s", str(tmp_path / "schedule"), "--loglevel", "WARNING",
    ]  # fmt: skip
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    beat = subprocess.Popen(command, cwd=ROOT, env=env, start_new_session=True)
    try:
        wait_until(lambda: sql("SELECT count(*) FROM heartbeats WHERE component = 'beat'").scalar())
    finally:
        os.killpg(beat.pid, signal.SIGTERM)
        beat.wait(10)
        sql("DELETE FROM heartbeats WHERE component IN ('beat', 'worker')")


def test_killed_worker_job_retries_after_claim_expires():
    job_id = new_job(HANG_FIRST)
    with celery_worker() as first:
        publish(job_id, "profile")
        wait_until(lambda: len(runs(job_id)) == 1)
        os.killpg(first.pid, signal.SIGKILL)
        first.wait(10)
    assert tuple(job_row(job_id)) == ("claimed", 1)

    # The claim is still valid, so the sweeper leaves the job alone.
    assert sweep_jobs() == 0
    # Fast-forward the 90-second claim instead of waiting for it.
    sql("UPDATE jobs SET claimed_until = now() - interval '1 second' WHERE id = :j", j=job_id)

    with celery_worker():
        assert sweep_jobs() == 1
        wait_done(job_id)
    assert job_row(job_id).attempts == 2
    attempts = [(r.attempt, r.finished_at is not None) for r in runs(job_id)]
    assert attempts == [(1, False), (2, True)]
