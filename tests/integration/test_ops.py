"""Purge, restore, health, and the backup-and-restore drill against PostgreSQL (plan S16.5).

Purge and restore tests run in a transaction that rolls back. The drill runs the real
`pg_dump`, `age`, and `pg_restore` inside the app image on the test stack's network:
back up, decrypt with a test key, restore into a fresh database, run `restore mark`, and
check that automation is blocked there.
"""

import subprocess
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select, text
from sqlalchemy.exc import OperationalError, ProgrammingError

from app.budget.blockers import active_blockers, paused
from app.dashboard import main as dashboard
from app.db.models.decisions import OutboundMessage, ReviewItem
from app.db.models.handoffs import Milestone
from app.db.models.system import Heartbeat, Setting
from app.db.models.users import Session as StaffSession
from app.db.models.users import User, login_attempts
from app.db.session import SessionLocal, get_engine, transaction
from app.ops import purge
from app.sending.profile import due_for_lookup
from app.tools import restore
from tests.support.rows import Rows
from tests.support.webhook import TEST_PAGE_ID

AD = {"ad_id": "120000000000009", "ref": "spring-offer", "source": "ADS", "at": "2026-01-01"}


@pytest.fixture
def db():
    with SessionLocal(bind=get_engine()) as session:
        yield session
        session.rollback()


def now(session):
    return session.scalar(select(func.now()))


# --- purge ---------------------------------------------------------------------------------


def test_purge_removes_expired_sessions_and_old_login_attempts(db):
    user = User(email="purge@rows.test", name="P", role="rep", password_hash="x")
    db.add(user)
    db.flush()
    at = now(db)
    for token, expires in ((b"old", at - timedelta(seconds=1)), (b"live", at + timedelta(hours=1))):
        db.add(StaffSession(token_hash=token, user_id=user.id, csrf_token="c", expires_at=expires))
    db.execute(insert(login_attempts), [
        {"key": "purge-old", "at": at - timedelta(days=2)},
        {"key": "purge-new", "at": at - timedelta(minutes=5)},
    ])  # fmt: skip
    db.flush()
    counts = purge.purge(db)
    assert counts["sessions"] >= 1 and counts["login_attempts"] >= 1
    tokens = db.scalars(select(StaffSession.token_hash).where(StaffSession.user_id == user.id))
    assert list(tokens) == [b"live"]
    keys = db.scalars(select(login_attempts.c.key).where(login_attempts.c.key.like("purge-%")))
    assert list(keys) == ["purge-new"]


def customer(db, psid: str, age: timedelta) -> Rows:
    """A customer last seen `age` ago, with a name, an ad referral, texts, and a reply."""
    at = now(db) - age
    rows = Rows(db, psid, first_name="Nimal", first_referral=AD, last_referral=AD,
                last_inbound_at=at)  # fmt: skip
    rows.event(at, text="mata link eka ona")
    rows.event(at, kind="referral", payload="spring-offer")
    rows.outbound("sent", at, rendered_text="Hari Nimal, menna link eka")
    return rows


def texts(db, rows: Rows) -> dict:
    conv = rows.conv
    db.refresh(conv)
    events = db.execute(
        text("SELECT text, payload FROM events WHERE conversation_id = :c ORDER BY id"),
        {"c": conv.id},
    ).all()
    replies = db.scalars(
        select(OutboundMessage.rendered_text).where(OutboundMessage.conversation_id == conv.id)
    ).all()
    return {
        "name": conv.first_name, "first": conv.first_referral, "last": conv.last_referral,
        "events": [tuple(e) for e in events], "replies": replies,
    }  # fmt: skip


def test_without_a_retention_period_the_purge_keeps_all_text(db):
    old = customer(db, "old", timedelta(days=400))
    db.merge(Setting(key="retention_days_text", value=None))
    counts = purge.purge(db)
    assert set(counts) == {"sessions", "login_attempts", "fbweb_commands"}
    assert texts(db, old)["name"] == "Nimal"


def test_retention_nulls_old_text_and_keeps_counts(db):
    old, recent = customer(db, "old", timedelta(days=31)), customer(db, "new", timedelta(days=29))
    db.merge(Setting(key="retention_days_text", value=30))
    before = db.execute(text("SELECT count(*) FROM events")).scalar()
    counts = purge.purge(db)
    assert counts["events"] >= 2 and counts["outbound_messages"] >= 1
    assert counts["conversations"] >= 1
    trimmed = {"ad_id": AD["ad_id"], "at": AD["at"]}
    assert texts(db, old) == {
        "name": None, "first": trimmed, "last": trimmed,
        # The customer's text and the referral's ref are gone; the reply's event had none.
        "events": [(None, None), (None, None), (None, None)], "replies": [None],
    }  # fmt: skip
    kept = texts(db, recent)
    assert (kept["name"], kept["first"]) == ("Nimal", AD)
    assert kept["replies"] == ["Hari Nimal, menna link eka"]
    assert ("mata link eka ona", None) in kept["events"]
    assert db.execute(text("SELECT count(*) FROM events")).scalar() == before
    assert purge.forget(db, conversation_id=old.conv.id) == {
        "events": 0, "outbound_messages": 0, "conversations": 0, "milestones": 0, "decisions": 0,
        "review_items": 0,
    }  # fmt: skip


@pytest.mark.parametrize("value", [0, -5, "soon", [30]])
def test_a_bad_retention_value_is_ignored(db, value, caplog):
    old = customer(db, "old", timedelta(days=400))
    db.merge(Setting(key="retention_days_text", value=value))
    assert purge.retention_days(db) is None
    purge.purge(db)
    assert texts(db, old)["name"] == "Nimal"
    assert "retention_days_text ignored" in caplog.text


def test_forget_one_conversation_leaves_the_others(db):
    one, other = customer(db, "one", timedelta(days=1)), customer(db, "two", timedelta(days=1))
    assert purge.forget(db, conversation_id=one.conv.id) == {
        "events": 2, "outbound_messages": 1, "conversations": 1, "milestones": 0, "decisions": 0,
        "review_items": 0,
    }  # fmt: skip
    assert texts(db, one)["name"] is None and texts(db, other)["name"] == "Nimal"


def test_forget_covers_staff_text_and_keeps_the_name_from_coming_back(db):
    rows = customer(db, "one", timedelta(days=40))
    conv = rows.conv
    conv.first_name_at = now(db) - timedelta(days=40)  # due for the 30-day refresh
    staff = User(email="staff@rows.test", name="S", role="rep", password_hash="x")
    db.add(staff)
    db.flush()
    out = db.scalars(select(OutboundMessage).where(OutboundMessage.conversation_id == conv.id))
    review = ReviewItem(outbound_id=out.one().id, note="Nimal asked twice")
    db.add_all([
        review,
        Milestone(conversation_id=conv.id, kind="DOWNLOAD_REPORTED",
                  evidence="Nimal sent a screenshot", recorded_by=staff.id),
        Milestone(conversation_id=conv.id, kind="LINK_SENT", evidence="outbound:1"),
    ])  # fmt: skip
    db.flush()
    counts = purge.forget(db, conversation_id=conv.id)
    assert (counts["milestones"], counts["review_items"]) == (1, 1)
    evidence = dict(db.execute(
        select(Milestone.kind, Milestone.evidence).where(Milestone.conversation_id == conv.id)
    ).all())  # fmt: skip
    assert evidence == {"DOWNLOAD_REPORTED": purge.DELETED, "LINK_SENT": "outbound:1"}
    db.refresh(review)
    db.refresh(conv)
    assert review.note is None and conv.first_name is None
    assert not due_for_lookup(conv.first_name_at, now(db))  # no profile job fetches it back


def test_purge_task_commits(caplog):
    caplog.set_level("INFO")
    purge.purge_expired()
    assert "purge_expired: {'sessions'" in caplog.text


# --- restore -------------------------------------------------------------------------------


def test_restore_mark_blocks_automation_and_marks_in_flight_sends(db):
    db.execute(text("UPDATE automation_blockers SET resolved_at = now() WHERE resolved_at IS NULL"))
    rows = Rows(db)
    at = now(db) - timedelta(minutes=10)
    flying = rows.outbound("dispatching", at)
    no_time = rows.outbound("dispatching", at)
    no_time.dispatched_at = None
    unsure = rows.outbound("uncertain", at, error_code="timeout")
    done = rows.outbound("sent", at)
    db.flush()

    result = restore.mark(db)
    assert result["blocker_opened"] is True and result["marked"] == 2
    assert result["uncertain"] >= 3
    for out in (flying, no_time, unsure, done):
        db.refresh(out)
    assert (flying.status, flying.error_code, flying.dispatched_at) == ("uncertain", "restored", at)
    assert no_time.status == "uncertain" and no_time.dispatched_at is not None
    assert (unsure.error_code, done.status) == ("timeout", "sent")  # unchanged
    assert [b.kind for b in active_blockers(db)] == ["RESTORED"]
    assert paused(db, TEST_PAGE_ID) == "MANUAL_PAUSE"  # RESTORED stops every Page
    assert restore.mark(db)["blocker_opened"] is False  # running it twice is harmless


def test_restore_command(monkeypatch, capsys):
    def mark(session):
        return {"blocker_opened": True, "marked": 2, "uncertain": 5}

    monkeypatch.setattr(restore, "mark", mark)
    assert restore.main(["mark"]) == 0
    out = capsys.readouterr().out
    assert "RESTORED blocker opened. Automated replies are stopped." in out
    assert "2 in-flight sends marked uncertain; 5 uncertain in all." in out
    monkeypatch.setattr(restore, "mark", lambda s: {**mark(s), "blocker_opened": False})
    restore.main(["mark"])
    assert "RESTORED blocker was already active." in capsys.readouterr().out


# --- health --------------------------------------------------------------------------------


def test_healthz(monkeypatch):
    client = TestClient(dashboard.app)
    response = client.get("/healthz")
    assert (response.status_code, response.json()) == (
        200, {"database": "ok", "migrations": "current"},
    )  # fmt: skip
    head = dashboard.migration_scripts().get_current_head()
    assert dashboard.migration_state(head) == "current"
    assert dashboard.migration_state("0001") == "behind"
    assert dashboard.migration_state("9999_newer_release") == "ahead"  # after a rollback
    assert dashboard.migration_state(None) == "behind"
    for state, code in (("behind", 503), ("ahead", 200)):
        monkeypatch.setattr(dashboard, "migration_state", lambda current, s=state: s)
        response = client.get("/healthz")
        assert (response.status_code, response.json()["migrations"]) == (code, state)
    monkeypatch.undo()

    def never_migrated():
        raise ProgrammingError("SELECT version_num", {}, Exception("no alembic_version"))

    monkeypatch.setattr(dashboard, "transaction", never_migrated)
    response = client.get("/healthz")
    assert (response.status_code, response.json()["migrations"]) == (503, "behind")

    def down():
        raise OperationalError("SELECT 1", {}, Exception("refused"))

    monkeypatch.setattr(dashboard, "transaction", down)
    response = client.get("/healthz")
    assert (response.status_code, response.json()) == (503, {"database": "unreachable"})


# --- the drill -----------------------------------------------------------------------------

NETWORK = "eta-test_default"
IMAGE = "eta-support:dev"
LIVE = "postgresql+psycopg://eta:test@postgres:5432/eta"
DRILL = """
set -eu
age-keygen -o /tmp/key.txt 2>/dev/null
export BACKUP_AGE_RECIPIENT="$(age-keygen -y /tmp/key.txt)" BACKUP_DIR=/tmp/backups
python -m app.ops.backup
file="$(ls /tmp/backups/eta-*.dump.age)"
echo "HEADER $(head -c 21 "$file")"
psql -q postgresql://eta:test@postgres/eta -c 'DROP DATABASE IF EXISTS eta_restore' \\
  -c 'CREATE DATABASE eta_restore'
export DATABASE_URL=postgresql+psycopg://eta:test@postgres:5432/eta_restore
python -m app.tools.restore load "$file" --key /tmp/key.txt
psql -q postgresql://eta:test@postgres/eta_restore -c 'CREATE TABLE newer_release (x int)'
python -m app.tools.restore load "$file" --key /tmp/key.txt  # again, over a "newer" schema
left="SELECT count(*) FROM pg_tables WHERE tablename = 'newer_release'"
echo "LEFTOVER $(psql -tA postgresql://eta:test@postgres/eta_restore -c "$left")"
python -m app.tools.restore mark
python -c '
from sqlalchemy import select
from app.budget.blockers import active_blockers, paused
from app.db.models.pages import Page
from app.db.session import transaction
with transaction() as s:
    page = s.scalar(select(Page.id).where(Page.status == "active").order_by(Page.id).limit(1))
    kinds = ",".join(sorted(b.kind for b in active_blockers(s)))
    print("PAUSED", paused(s, page), "BLOCKERS", kinds)
'
"""


@pytest.fixture
def drill_cleanup():
    with transaction() as session:
        beat = session.get(Heartbeat, ("backup", "backup"))
        saved = beat.at if beat else None
    yield
    with get_engine().connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("DROP DATABASE IF EXISTS eta_restore WITH (FORCE)"))
    with transaction() as session:
        beat = session.get(Heartbeat, ("backup", "backup"))
        if saved is None and beat is not None:
            session.delete(beat)
        elif beat is not None:
            beat.at = saved


def test_backup_and_restore_drill(drill_cleanup):
    result = subprocess.run(  # noqa: S603
        ["docker", "run", "--rm", "--network", NETWORK, "-e", "APP_ENV=test",  # noqa: S607
         "-e", f"DATABASE_URL={LIVE}", "-e", "REDIS_URL=redis://:test@redis:6379/0",
         IMAGE, "sh", "-c", DRILL],
        capture_output=True, text=True, timeout=300, check=False,
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "Backup written: /tmp/backups/eta-" in out
    assert "HEADER age-encryption.org/v1" in out  # encrypted, not a plain dump
    assert out.count("Restored eta-") == 2
    assert "LEFTOVER 0" in out  # the second load emptied the schema first
    assert "RESTORED blocker opened. Automated replies are stopped." in out
    status = out.split("PAUSED ", 1)[1]
    assert not status.startswith("None") and "RESTORED" in status.split("BLOCKERS ")[1]
    with transaction() as session:
        beat = session.get(Heartbeat, ("backup", "backup"))
        assert beat is not None and now(session) - beat.at < timedelta(minutes=5)
        # The live database is untouched: no RESTORED blocker there.
        assert "RESTORED" not in {b.kind for b in active_blockers(session)}
