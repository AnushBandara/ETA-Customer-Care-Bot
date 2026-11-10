"""Backups, rotation, the smoke check, and the restore command without a database (plan S16).

The backup tests put stand-in `pg_dump` and `age` programs first on PATH, so the real pipe,
error, and rename code runs. tests/integration/test_ops.py runs the real programs.
"""

import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.config import get_settings
from app.ops import backup, purge, smoke
from app.tools import restore

NOW = datetime(2026, 11, 10, 20, 30, tzinfo=UTC)
DSN = "postgresql+psycopg://eta:s3cret@postgres:5432/eta"


def program(folder: Path, name: str, script: str) -> None:
    path = folder / name
    path.write_text(f"#!/bin/sh\n{script}\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def stamp(at: datetime) -> str:
    return f"eta-{at:%Y%m%dT%H%MZ}.dump.age"


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Stand-in programs: pg_dump prints its arguments and password, age its recipient and
    then its input. Returns (backup folder, bin folder, heartbeats written)."""
    bin_dir, out = tmp_path / "bin", tmp_path / "backups"
    bin_dir.mkdir()
    program(bin_dir, "pg_dump", 'printf "DUMP %s|PW=%s" "$*" "$PGPASSWORD"')
    program(bin_dir, "age", 'printf "AGE[%s]" "$2"; cat')
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    settings = get_settings().model_copy(
        update={"backup_dir": str(out), "backup_age_recipient": " age1test ", "database_url": DSN}
    )
    monkeypatch.setattr(backup, "get_settings", lambda: settings)
    beats = []
    monkeypatch.setattr(backup, "record_heartbeat", lambda *args: beats.append(args))
    return out, bin_dir, beats


def test_pg_target_keeps_the_password_out_of_the_arguments():
    assert backup.pg_target(DSN) == (
        "postgresql://eta@postgres:5432/eta", {"PGPASSWORD": "s3cret"},
    )  # fmt: skip
    assert backup.pg_target("postgresql+psycopg://eta@db/eta") == ("postgresql://eta@db/eta", {})


def test_backup_pipes_the_dump_through_age(env):
    out, _, beats = env
    path = backup.backup(NOW)
    assert path == out / "eta-20261110T2030Z.dump.age"
    assert path.read_text() == (
        "AGE[age1test]DUMP -Fc --dbname postgresql://eta@postgres:5432/eta|PW=s3cret"
    )
    assert beats == [("backup", "backup")]
    assert [p.name for p in out.iterdir()] == [path.name]  # no .partial left


def test_backup_rotates_old_files(env):
    out, _, _ = env
    out.mkdir()
    older = [stamp(NOW - timedelta(days=d)) for d in range(1, 40)]
    for name in older:
        (out / name).write_text("x")
    (out / "notes.txt").write_text("keep me")
    new = backup.backup(NOW).name
    names = {p.name for p in out.iterdir()}
    everything = {new, *older}
    assert names == everything - backup.expired(everything) | {"notes.txt"}
    assert stamp(NOW - timedelta(days=39)) not in names and len(names) <= 1 + 14 + 8


@pytest.mark.parametrize(
    ("which", "script", "message"),
    [("pg_dump", "echo 'connection refused' >&2; exit 2", "pg_dump exited 2: connection refused"),
     ("age", "cat >/dev/null; echo 'bad recipient' >&2; exit 1", "age exited 1: bad recipient"),
     ("age", "cat >/dev/null", "the backup file is empty")],
)  # fmt: skip
def test_a_failed_backup_leaves_no_file_and_no_heartbeat(env, which, script, message):
    out, bin_dir, beats = env
    program(bin_dir, which, script)
    with pytest.raises(backup.BackupError, match=message):
        backup.backup(NOW)
    assert list(out.iterdir()) == [] and beats == []


def test_a_backup_that_runs_too_long_is_stopped(env, monkeypatch):
    out, bin_dir, beats = env
    program(bin_dir, "pg_dump", "sleep 5")
    monkeypatch.setattr(backup, "TIMEOUT", 0.2)
    with pytest.raises(backup.BackupError, match="longer than 0.2 s"):
        backup.backup(NOW)
    assert list(out.iterdir()) == [] and beats == []


def test_backup_needs_a_recipient(env, monkeypatch):
    settings = backup.get_settings().model_copy(update={"backup_age_recipient": "  "})
    monkeypatch.setattr(backup, "get_settings", lambda: settings)
    with pytest.raises(backup.BackupError, match="BACKUP_AGE_RECIPIENT is not set"):
        backup.backup(NOW)


def test_rotation_keeps_14_daily_and_8_weekly():
    daily = [stamp(NOW - timedelta(days=d)) for d in range(120)]
    earlier_today = stamp(NOW - timedelta(hours=3))
    gone = backup.expired([*daily, earlier_today, "eta-latest.dump.age", "other.txt"])
    kept = set(daily) - gone
    assert {stamp(NOW - timedelta(days=d)) for d in range(14)} <= kept
    assert earlier_today in gone  # its day already has a newer backup
    weeks = {datetime.strptime(n[4:17], "%Y%m%dT%H%M").isocalendar()[:2] for n in kept}
    assert len(weeks) == 8 and len(kept) <= 14 + 8
    assert "eta-latest.dump.age" not in gone and "other.txt" not in gone  # not backups


def test_a_labelled_backup_is_never_rotated_out(env):
    out, _, _ = env
    labelled = backup.backup(NOW - timedelta(hours=1), label="pre-upgrade")
    assert labelled.name == "eta-20261110T1930Z-pre-upgrade.dump.age"
    backup.backup(NOW)  # the same day: an unlabelled one would be rotated out
    old = [stamp(NOW - timedelta(days=d)) for d in range(1, 200)]
    assert labelled.name not in backup.expired([labelled.name, *old])
    assert labelled.exists()


@pytest.mark.parametrize("label", ["", "Upper", "-x", "a b", "x" * 31, "../up"])
def test_backup_labels_are_checked(env, label):
    with pytest.raises(backup.BackupError, match="a label is"):
        backup.backup(NOW, label=label)


def test_rotation_with_few_files_keeps_all():
    files = [stamp(NOW - timedelta(days=d)) for d in (0, 1, 7, 30)]
    assert backup.expired(files) == set()


def test_backup_task_and_command(monkeypatch, caplog, capsys):
    caplog.set_level("INFO")

    def fail():
        raise backup.BackupError("pg_dump exited 2: no route")

    monkeypatch.setattr(backup, "backup", fail)
    backup.backup_database()
    assert "backup failed: pg_dump exited 2: no route" in caplog.text
    monkeypatch.setattr(backup, "backup", lambda label=None: fail())
    assert backup.main([]) == 1
    assert "Backup failed: pg_dump exited 2: no route" in capsys.readouterr().err
    labels = []

    def written(label=None):
        labels.append(label)
        return Path(f"/backups/eta-x{'-' + label if label else ''}.dump.age")

    monkeypatch.setattr(backup, "backup", written)
    backup.backup_database()
    assert "backup written: eta-x.dump.age" in caplog.text
    assert backup.main([]) == 0
    assert "Backup written: /backups/eta-x-manual.dump.age" in capsys.readouterr().out
    assert backup.main(["--label", "pre-upgrade"]) == 0
    assert labels == [None, "manual", "pre-upgrade"]  # the nightly task has no label


def test_backup_task_time_limits_cover_the_dump():
    assert backup.backup_database.time_limit > backup.backup_database.soft_time_limit
    assert backup.backup_database.soft_time_limit > backup.TIMEOUT


# --- smoke ---------------------------------------------------------------------------------


def test_each_smoke_check_gets_its_own_wait(monkeypatch):
    clock = iter([0, 59, 61, 100, 159])  # check a starts at 0, b at 100
    monkeypatch.setattr(smoke.time, "monotonic", lambda: next(clock))
    answers = {"http://a": iter([503, 200]), "http://b": iter([503, 403])}
    monkeypatch.setattr(smoke, "status", lambda url: next(answers[url]))
    checks = (("a", "http://a", 200), ("b", "http://b", 403))
    assert smoke.run(checks, wait=60, sleep=lambda s: None) == []


def test_smoke_waits_for_slow_services(monkeypatch):
    answers = {"http://a": iter(["ConnectError", 503, 200]), "http://b": iter([403])}
    monkeypatch.setattr(smoke, "status", lambda url: next(answers[url]))
    pauses = []
    checks = (("a", "http://a", 200), ("b", "http://b", 403))
    assert smoke.run(checks, wait=60, sleep=pauses.append) == []
    assert pauses == [smoke.PAUSE, smoke.PAUSE]


def test_smoke_reports_what_failed(monkeypatch, capsys):
    monkeypatch.setattr(smoke, "status", lambda url: "ConnectError" if "webhook" in url else 200)
    assert smoke.run(wait=0) == ["webhook: expected 403, got ConnectError"]
    monkeypatch.setattr(smoke, "WAIT", 0)
    assert smoke.main() == 1
    assert "FAIL webhook: expected 403, got ConnectError" in capsys.readouterr().err
    monkeypatch.setattr(smoke, "status", lambda url: 200 if "healthz" in url else 403)
    assert smoke.main() == 0
    assert "Smoke check passed." in capsys.readouterr().out


def test_smoke_status_names_connection_errors():
    assert smoke.status("http://127.0.0.1:9/") == "ConnectError"


def test_smoke_checks_the_dashboard_and_the_webhook():
    assert [(name, expected) for name, _, expected in smoke.CHECKS] == [
        ("dashboard health", 200), ("webhook", 403),
    ]  # fmt: skip


# --- restore and purge arguments -----------------------------------------------------------


@pytest.mark.parametrize("argv", [[], ["undo"]])
def test_restore_needs_the_mark_command(argv):
    with pytest.raises(SystemExit):
        restore.main(argv)


@pytest.mark.parametrize("args", [{}, {"conversation_id": 1, "before": NOW}])
def test_forget_needs_exactly_one_scope(args):
    with pytest.raises(ValueError, match="exactly one"):
        purge.forget(None, **args)


# --- restore load --------------------------------------------------------------------------


@pytest.fixture
def loader(tmp_path, monkeypatch):
    """Stand-ins: age prints the file, pg_restore turns it into a script with the PG17-only
    SET, and psql 'commits' (writes db.sql) only when its input ends normally."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    db = tmp_path / "db.sql"
    program(bin_dir, "age", 'cat "$4"')
    program(bin_dir, "pg_restore", 'echo "SET transaction_timeout = 0;"; cat')
    program(bin_dir, "psql", f'cat > "{db}.partial" && echo "PW=$PGPASSWORD" >> "{db}.partial" '
                             f'&& mv "{db}.partial" "{db}"')  # fmt: skip
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    settings = get_settings().model_copy(update={"database_url": DSN})
    monkeypatch.setattr(restore, "get_settings", lambda: settings)
    backup_file, key = tmp_path / "eta-x.dump.age", tmp_path / "key.txt"
    backup_file.write_text("CREATE TABLE t ();\nCOPY t FROM stdin;\n\\.\n")
    key.write_text("AGE-SECRET-KEY-1TEST")
    return backup_file, key, db, bin_dir


def test_load_drops_the_pg17_setting_and_commits(loader):
    backup_file, key, db, _ = loader
    restore.load(backup_file, key)
    assert db.read_text() == (
        restore.EMPTY_SCHEMAS.decode() + "CREATE TABLE t ();\nCOPY t FROM stdin;\n\\.\nPW=s3cret\n"
    )


def test_load_never_commits_half_a_backup(loader):
    backup_file, key, db, bin_dir = loader
    program(bin_dir, "age", 'head -c 10 "$4"; echo "age: wrong key" >&2; exit 1')
    with pytest.raises(restore.RestoreError, match="age exited 1: age: wrong key"):
        restore.load(backup_file, key)
    assert not db.exists()


def test_load_reports_a_psql_error(loader):
    backup_file, key, db, bin_dir = loader
    program(bin_dir, "psql", 'head -c 1 >/dev/null; echo "ERROR: boom" >&2; exit 3')
    with pytest.raises(restore.RestoreError, match="psql exited 3: ERROR: boom"):
        restore.load(backup_file, key)


def test_load_needs_both_files(loader, tmp_path):
    backup_file, key, _, _ = loader
    with pytest.raises(restore.RestoreError, match="no such file"):
        restore.load(tmp_path / "missing.dump.age", key)
    with pytest.raises(restore.RestoreError, match="no such file"):
        restore.load(backup_file, tmp_path / "missing.txt")


def test_load_command(loader, capsys):
    backup_file, key, db, _ = loader
    assert restore.main(["load", str(backup_file), "--key", str(key)]) == 0
    assert "Restored eta-x.dump.age. Next: run the migrations" in capsys.readouterr().out
    assert restore.main(["load", str(backup_file), "--key", str(key) + ".no"]) == 1
    assert "Restore failed, the database is unchanged: no such file" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        restore.main(["load", str(backup_file)])  # the key is required


def test_load_when_psql_stops_reading(loader):
    backup_file, key, db, bin_dir = loader
    backup_file.write_text("INSERT INTO t VALUES (1);\n" * 20_000)  # more than a pipe holds
    program(bin_dir, "pg_restore", "sleep 0.3; cat")  # psql is gone before the first line
    program(bin_dir, "psql", 'echo "FATAL: password authentication failed" >&2; exit 2')
    with pytest.raises(restore.RestoreError, match="psql exited 2: FATAL: password"):
        restore.load(backup_file, key)
    assert not db.exists()
