"""Job claim SQL, the sweeper, the conversation lock, heartbeats, and run_job against the real
database (design §8). No Celery worker: publishing is recorded instead.
"""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.db.session import SessionLocal, get_engine, transaction
from app.jobs import claims, sweeper, tasks
from app.jobs.claims import (
    CLAIM_SECONDS,
    ClaimLost,
    cancel_jobs,
    claim,
    complete,
    create_job,
    fail,
    retry_later,
)
from app.jobs.heartbeats import record_heartbeat
from app.jobs.locks import conversation_lock


def sql(statement: str, **params):
    with get_engine().begin() as conn:
        return conn.execute(text(statement), params)


@pytest.fixture(autouse=True)
def clean():
    sql("INSERT INTO pages (id, name) VALUES ('p-claims', 'Claims') ON CONFLICT DO NOTHING")
    yield
    sql("DELETE FROM jobs")
    sql("DELETE FROM conversations WHERE page_id = 'p-claims'")
    sql("DELETE FROM pages WHERE id = 'p-claims'")
    sql("DELETE FROM heartbeats WHERE component = 'test'")


@pytest.fixture
def published(monkeypatch):
    calls = []
    monkeypatch.setattr(tasks, "publish", lambda *args: calls.append(args) or True)
    monkeypatch.setattr(sweeper, "publish", lambda *args: calls.append(args) or True)
    return calls


def new_job(kind="decide", queue="inbound", conversation_id=None, due_in: float = 0) -> int:
    with transaction() as session:
        due_at = session.execute(text("SELECT now()")).scalar() + timedelta(seconds=due_in)
        return create_job(session, kind, queue, f"t:{uuid.uuid4()}", conversation_id, 7, due_at)


def row(job_id):
    return sql("SELECT * FROM jobs WHERE id = :j", j=job_id).one()


def conversation(psid="u1") -> int:
    return sql(
        "INSERT INTO conversations (page_id, psid) VALUES ('p-claims', :p) RETURNING id", p=psid
    ).scalar()


# --- create and claim ---------------------------------------------------------------------


def test_create_job_is_idempotent():
    with transaction() as session:
        first = create_job(session, "send", "send", "send:1", ref_id=5)
        second = create_job(session, "send", "send", "send:1", ref_id=5)
    assert first is not None and second is None
    job = row(first)
    assert (job.status, job.attempts, job.ref_id, job.queue) == ("pending", 0, 5, "send")


def test_claim_due_pending_job():
    job_id = new_job()
    job = claim(job_id)
    assert (job.id, job.status, job.attempts, job.ref_id) == (job_id, "claimed", 1, 7)
    db = row(job_id)
    seconds = (db.claimed_until - db.updated_at).total_seconds()
    assert CLAIM_SECONDS - 1 < seconds <= CLAIM_SECONDS


def test_claim_refuses_not_due_job():
    assert claim(new_job(due_in=60)) is None


def test_claim_refuses_job_already_claimed():
    job_id = new_job()
    assert claim(job_id) is not None
    assert claim(job_id) is None
    assert row(job_id).attempts == 1


def test_claim_takes_over_expired_claim():
    job_id = new_job()
    claim(job_id)
    sql("UPDATE jobs SET claimed_until = now() - interval '1 second' WHERE id = :j", j=job_id)
    assert claim(job_id).attempts == 2


@pytest.mark.parametrize("status", ["done", "cancelled", "failed"])
def test_claim_refuses_finished_job(status):
    job_id = new_job()
    sql("UPDATE jobs SET status = :s WHERE id = :j", s=status, j=job_id)
    assert claim(job_id) is None


def test_claim_unknown_job():
    assert claim(-1) is None


# --- finish -------------------------------------------------------------------------------


def test_complete():
    job = claim(new_job())
    with transaction() as session:
        complete(session, job)
    assert (row(job.id).status, row(job.id).claimed_until) == ("done", None)


def test_finish_twice_raises_claim_lost():
    job = claim(new_job())
    with transaction() as session:
        complete(session, job)
    with pytest.raises(ClaimLost), transaction() as session:
        complete(session, job)


def test_stale_claim_cannot_finish_and_its_work_rolls_back():
    job_id = new_job()
    stale = claim(job_id)
    sql("UPDATE jobs SET claimed_until = now() - interval '1 second' WHERE id = :j", j=job_id)
    current = claim(job_id)
    with pytest.raises(ClaimLost), transaction() as session:
        stale_work = text("UPDATE jobs SET last_error = 'stale work' WHERE id = :j")
        session.execute(stale_work, {"j": job_id})
        complete(session, stale)
    assert row(job_id).last_error is None  # the stale worker's work was rolled back
    with transaction() as session:
        complete(session, current)
    assert row(job_id).status == "done"


def test_retry_later_publishes_after_commit(published):
    job = claim(new_job())
    with transaction() as session:
        retry_later(session, job, 5, "lock busy")
        assert published == []  # not before the commit
    assert published == [(job.id, "inbound", 5)]
    db = row(job.id)
    assert (db.status, db.enqueued_at, db.claimed_until, db.last_error) == (
        "pending", None, None, "lock busy",
    )  # fmt: skip
    assert 4 < (db.due_at - db.updated_at).total_seconds() <= 5
    assert claim(job.id) is None  # not due yet


def test_lock_wait_does_not_count_as_an_attempt(published):
    job = claim(new_job())
    with transaction() as session:
        retry_later(session, job, 0, "lock busy", counts=False)
    assert row(job.id).attempts == 0
    assert claim(job.id).attempts == 1


def test_retry_later_rolled_back_publishes_nothing(published):
    job = claim(new_job())
    with pytest.raises(RuntimeError), transaction() as session:
        retry_later(session, job, 1)
        raise RuntimeError
    assert published == []
    assert row(job.id).status == "claimed"


def test_fail_truncates_error():
    job = claim(new_job())
    with transaction() as session:
        fail(session, job, "x" * 600)
    db = row(job.id)
    assert db.status == "failed"
    assert len(db.last_error) == claims.MAX_ERROR_LENGTH


def test_cancel_jobs_only_pending_of_given_kinds():
    conv, other = conversation("u1"), conversation("u2")
    decide = new_job("decide", conversation_id=conv)
    send = new_job("send", "send", conversation_id=conv)
    labels = new_job("label_sync", "labels", conversation_id=conv)
    claimed = new_job("decide", conversation_id=conv)
    claim(claimed)
    elsewhere = new_job("decide", conversation_id=other)
    with transaction() as session:
        assert cancel_jobs(session, conv, ["decide", "send"]) == 2
    status = {j: row(j).status for j in (decide, send, labels, claimed, elsewhere)}
    assert status == {
        decide: "cancelled", send: "cancelled", labels: "pending", claimed: "claimed",
        elsewhere: "pending",
    }  # fmt: skip


# --- sweeper ------------------------------------------------------------------------------


def test_sweeper_republishes_due_and_expired_jobs(published):
    lost = new_job()
    later = new_job(due_in=60)
    recent = new_job()
    sql("UPDATE jobs SET enqueued_at = now() - interval '5 seconds' WHERE id = :j", j=recent)
    old = new_job("send", "send")
    sql("UPDATE jobs SET enqueued_at = now() - interval '31 seconds' WHERE id = :j", j=old)
    expired = new_job()
    claim(expired)
    sql("UPDATE jobs SET claimed_until = now() - interval '1 second' WHERE id = :j", j=expired)
    running = new_job()
    claim(running)

    assert sweeper.sweep_jobs() == 3
    assert sorted(published) == sorted([(lost, "inbound"), (old, "send"), (expired, "inbound")])
    assert row(lost).enqueued_at is not None
    assert row(later).enqueued_at is None
    published.clear()
    assert sweeper.sweep_jobs() == 0  # each job at most once per 30 seconds
    sql("UPDATE jobs SET enqueued_at = now() - interval '31 seconds' WHERE id = :j", j=expired)
    assert sweeper.sweep_jobs() == 1  # an expired claim stays due until a worker claims it
    assert published == [(expired, "inbound")]


# --- run_job in process -------------------------------------------------------------------


def test_run_job_runs_handler(monkeypatch):
    seen = []

    def handler(job):
        seen.append(job.id)
        with transaction() as session:
            complete(session, job)

    monkeypatch.setitem(tasks.HANDLERS, "decide", handler)
    job_id = new_job()
    tasks.run_job(job_id)
    tasks.run_job(job_id)  # duplicate delivery does nothing
    assert seen == [job_id]
    assert row(job_id).status == "done"


def test_run_job_records_unexpected_error_and_retries(monkeypatch, published):
    def handler(job):
        raise ValueError("customer said something private")

    monkeypatch.setitem(tasks.HANDLERS, "decide", handler)
    job_id = new_job()
    tasks.run_job(job_id)
    db = row(job_id)
    assert (db.status, db.attempts, db.last_error) == ("pending", 1, "ValueError")
    assert published == [(job_id, "inbound", tasks.backoff(1))]


def test_run_job_fails_job_claimed_too_often(monkeypatch):
    called = []
    monkeypatch.setitem(tasks.HANDLERS, "decide", called.append)
    job_id = new_job()
    sql("UPDATE jobs SET attempts = :n WHERE id = :j", n=tasks.MAX_ATTEMPTS, j=job_id)
    tasks.run_job(job_id)  # claim makes it MAX_ATTEMPTS + 1
    assert called == []
    assert (row(job_id).status, row(job_id).last_error) == ("failed", "too many attempts")


def test_run_job_without_handler_fails(monkeypatch):
    monkeypatch.delitem(tasks.HANDLERS, "decide", raising=False)
    job_id = new_job()
    tasks.run_job(job_id)
    assert (row(job_id).status, row(job_id).last_error) == ("failed", "no handler for kind decide")


# --- lock and heartbeat -------------------------------------------------------------------


def test_conversation_lock_is_exclusive_until_commit():
    with SessionLocal(bind=get_engine()) as first, SessionLocal(bind=get_engine()) as second:
        assert conversation_lock(first, 41) is True
        assert conversation_lock(second, 41) is False
        assert conversation_lock(second, 42) is True
        first.commit()
        assert conversation_lock(second, 41) is True
        second.rollback()


def test_record_heartbeat_upserts():
    record_heartbeat("test", "w1")
    first = sql("SELECT at FROM heartbeats WHERE component = 'test'").scalar_one()
    record_heartbeat("test", "w1")
    rows = sql("SELECT at FROM heartbeats WHERE component = 'test'").all()
    assert len(rows) == 1 and rows[0].at > first


def test_a_job_that_arrives_early_goes_back_with_the_time_left(published):
    job_id = new_job(queue="send", due_in=5)
    tasks.run_job(job_id)
    [(published_id, queue, countdown)] = published
    assert (published_id, queue) == (job_id, "send") and 4 < countdown <= 5
    assert row(job_id).status == "pending" and row(job_id).attempts == 0


@pytest.mark.parametrize("status", ["done", "cancelled", "failed", "claimed"])
def test_a_finished_or_claimed_job_is_not_republished(published, status):
    job_id = new_job(due_in=5)
    sql("UPDATE jobs SET status = :s, claimed_until = now() + interval '1 minute' WHERE id = :i",
        s=status, i=job_id)  # fmt: skip
    tasks.run_job(job_id)
    tasks.run_job(999_999_999)  # unknown
    assert published == []


def test_no_job_id_publishes_nothing(published):
    with transaction() as session:
        tasks.publish_after_commit(session, None, "send")
    assert published == []
