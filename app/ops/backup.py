"""Encrypted database backups and their rotation (design §19.3, REL-02).

`pg_dump -Fc` is piped into `age -r BACKUP_AGE_RECIPIENT`, so no unencrypted dump ever
touches the disk. The file is written as `.partial` and renamed only when both programs
succeed. Success writes a `backup` heartbeat, which the `backup_failed` alert and the
dashboard health strip read. Rotation keeps the newest backup of each of the last 14 days
and of each of the last 8 weeks.

Run one now: `python -m app.ops.backup` (label `manual`), or `--label pre-upgrade` as the
upgrade scripts do. A labelled backup (`eta-<time>-<label>.dump.age`) is never rotated out,
so the restore point before an upgrade survives that night's backup. Delete those by hand.
"""

import argparse
import logging
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.engine import URL, make_url

from app.config import get_settings
from app.jobs.celery_app import app
from app.jobs.heartbeats import record_heartbeat

log = logging.getLogger(__name__)

DAILY, WEEKLY = 14, 8
TIMEOUT = 1800  # seconds for the dump; the Celery limits sit just above it
STAMP = "%Y%m%dT%H%MZ"
NAME = re.compile(r"^eta-(\d{8}T\d{4}Z)\.dump\.age$")  # nightly backups only
LABEL = re.compile(r"[a-z0-9][a-z0-9-]{0,29}")


class BackupError(RuntimeError):
    pass


def pg_target(dsn: str) -> tuple[str, dict[str, str]]:
    """A libpq URL without the password, and the environment that carries it, so the
    password never shows in the process list."""
    url = make_url(dsn)
    env = {"PGPASSWORD": url.password} if url.password else {}
    # A new URL, not url.set(password=None): set() treats None as "leave unchanged".
    plain = URL.create(
        "postgresql", username=url.username, host=url.host, port=url.port, database=url.database
    )
    return plain.render_as_string(hide_password=False), env


def backup(now: datetime | None = None, label: str | None = None) -> Path:
    """Write one encrypted backup, record success, rotate. Returns the new file."""
    if label is not None and not LABEL.fullmatch(label):
        raise BackupError("a label is 1-30 lowercase letters, digits, or hyphens")
    settings = get_settings()
    recipient = settings.backup_age_recipient.strip()
    if not recipient:
        raise BackupError("BACKUP_AGE_RECIPIENT is not set")
    folder = Path(settings.backup_dir)
    folder.mkdir(parents=True, exist_ok=True)
    suffix = f"-{label}" if label else ""
    final = folder / f"eta-{(now or datetime.now(UTC)).strftime(STAMP)}{suffix}.dump.age"
    partial = final.with_name(final.name + ".partial")
    target, secret = pg_target(settings.database_dsn)
    try:
        _dump(target, {**os.environ, **secret}, recipient, partial)
        partial.rename(final)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    record_heartbeat("backup", "backup")
    for name in sorted(expired(p.name for p in folder.iterdir())):
        (folder / name).unlink()
        log.info("backup rotated out: %s", name)
    return final


def _dump(target: str, env: dict[str, str], recipient: str, out_path: Path) -> None:
    with (
        out_path.open("wb") as out,
        tempfile.TemporaryFile() as dump_err,
        tempfile.TemporaryFile() as age_err,
    ):
        # Fixed programs from the image's PATH; the arguments are our own settings.
        dump = subprocess.Popen(  # noqa: S603
            ["pg_dump", "-Fc", "--dbname", target],  # noqa: S607
            stdout=subprocess.PIPE, stderr=dump_err, env=env,
        )  # fmt: skip
        enc = subprocess.Popen(  # noqa: S603
            ["age", "-r", recipient],  # noqa: S607
            stdin=dump.stdout, stdout=out, stderr=age_err,
        )  # fmt: skip
        dump.stdout.close()  # age owns the pipe now; pg_dump sees a closed reader
        try:
            enc.wait(timeout=TIMEOUT)
            dump.wait(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            dump.kill()
            enc.kill()
            dump.wait()
            enc.wait()
            raise BackupError(f"backup took longer than {TIMEOUT} s") from None
        for program, proc, err in (("pg_dump", dump, dump_err), ("age", enc, age_err)):
            if proc.returncode:
                err.seek(0)
                detail = err.read()[-500:].decode(errors="replace").strip()
                raise BackupError(f"{program} exited {proc.returncode}: {detail}")
    if out_path.stat().st_size == 0:
        raise BackupError("the backup file is empty")


def expired(names: Iterable[str]) -> set[str]:
    """Backup files that rotation removes. Other files in the folder are left alone."""
    backups = sorted(
        ((datetime.strptime(m[1], STAMP), name) for name in names if (m := NAME.match(name))),
        reverse=True,
    )
    days: list = []
    weeks: list = []
    keep = set()
    for at, name in backups:
        day, week = at.date(), at.isocalendar()[:2]
        if day not in days and len(days) < DAILY:
            days.append(day)
            keep.add(name)
        if week not in weeks and len(weeks) < WEEKLY:
            weeks.append(week)
            keep.add(name)
    return {name for _, name in backups} - keep


@app.task(ignore_result=True, time_limit=TIMEOUT + 120, soft_time_limit=TIMEOUT + 60)
def backup_database() -> None:
    """Beat task, daily at 02:00 Asia/Colombo. A failure is logged; no heartbeat is written,
    so `backup_failed` fires after 26 hours."""
    try:
        path = backup()
    except BackupError as exc:
        log.error("backup failed: %s", exc)
        return
    log.info("backup written: %s", path.name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.ops.backup")
    parser.add_argument("--label", default="manual", help="kept until deleted by hand")
    args = parser.parse_args(argv)
    try:
        path = backup(label=args.label)
    except BackupError as exc:
        print(f"Backup failed: {exc}", file=sys.stderr)
        return 1
    print(f"Backup written: {path}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
