"""Restoring a backup (design §19.3, REL-02). The steps are in Docs/runbook.md.

Usage:
  python -m app.tools.restore load /backups/eta-<time>.dump.age --key /backups/restore-key.txt
  python -m app.tools.restore mark

`load` decrypts the backup with the offline private key and replaces the database's contents
with it, in one transaction: any error leaves the database as it was. It empties both
schemas first, so tables from a newer release cannot survive the restore of an older backup
and then trip its migrations. The image's pg_restore
(17) writes `SET transaction_timeout`, which the PostgreSQL 16 server does not know, so the
archive goes through `pg_restore -f -` and that one line is dropped before `psql`.

`mark` then opens the RESTORED blocker, so no automated reply goes out, and marks every send
that was in flight when the backup was taken (`dispatching`) as `uncertain`, code
`restored`. The uncertain-send sweep hands each of those conversations to staff, who check
in Business Suite whether the reply reached the customer. An admin resolves RESTORED on the
Spend page after the reconciliation checklist.
"""

import argparse
import os
import subprocess
import sys
import tempfile
from itertools import chain
from pathlib import Path

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.budget.blockers import open_blocker
from app.config import get_settings
from app.db.models.decisions import OutboundMessage
from app.db.session import transaction
from app.ops.backup import pg_target

DETAILS = "Restored from a backup. Reconcile sends, handoffs, labels, and spend, then resume."
UNKNOWN_TO_PG16 = b"SET transaction_timeout"
# Runs inside the restore transaction, before the backup's own script.
EMPTY_SCHEMAS = (
    b"DROP SCHEMA IF EXISTS eval CASCADE;\n"
    b"DROP SCHEMA IF EXISTS public CASCADE;\n"
    b"CREATE SCHEMA public;\n"
)


class RestoreError(RuntimeError):
    pass


def load(backup: Path, key: Path) -> None:
    """Replace the database's contents with the backup. Raises RestoreError on any failure."""
    for path in (backup, key):
        if not path.is_file():
            raise RestoreError(f"no such file: {path}")
    target, secret = pg_target(get_settings().database_dsn)
    with tempfile.TemporaryFile() as errors:
        # Fixed programs from the image's PATH; the arguments are the operator's own files.
        decrypt = subprocess.Popen(  # noqa: S603
            ["age", "-d", "-i", str(key), str(backup)],  # noqa: S607
            stdout=subprocess.PIPE, stderr=errors,
        )  # fmt: skip
        script = subprocess.Popen(  # noqa: S603
            ["pg_restore", "--clean", "--if-exists", "--no-owner", "-f", "-"],  # noqa: S607
            stdin=decrypt.stdout, stdout=subprocess.PIPE, stderr=errors,
        )  # fmt: skip
        decrypt.stdout.close()
        psql = subprocess.Popen(  # noqa: S603
            ["psql", "-q", "-v", "ON_ERROR_STOP=1", "--single-transaction", "-d", target],  # noqa: S607
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors,
            env={**os.environ, **secret},
        )  # fmt: skip
        listening = True
        # Read pg_restore to the end, so it never blocks on a full pipe.
        for line in chain([EMPTY_SCHEMAS], script.stdout):
            if listening and not line.startswith(UNKNOWN_TO_PG16):
                try:
                    psql.stdin.write(line)
                except BrokenPipeError:
                    listening = False  # psql stopped on an error; its exit code says so
        codes = {"age": decrypt.wait(), "pg_restore": script.wait()}
        if any(codes.values()):
            # Half a backup must never be committed: psql dies before its COMMIT, so the
            # server rolls the whole transaction back.
            psql.kill()
            psql.wait()
        else:
            try:
                psql.stdin.close()  # end of script: psql commits
            except BrokenPipeError:
                pass
            codes["psql"] = psql.wait()
        if failed := [f"{name} exited {code}" for name, code in codes.items() if code]:
            errors.seek(0)
            detail = errors.read()[-800:].decode(errors="replace").strip()
            raise RestoreError(f"{', '.join(failed)}: {detail}")


def mark(session: Session) -> dict[str, int | bool]:
    opened = open_blocker(session, "RESTORED", DETAILS)
    in_flight = session.execute(
        update(OutboundMessage)
        .where(OutboundMessage.status == "dispatching")
        .values(
            status="uncertain", error_code="restored",
            # The sweep dates an uncertain send by its dispatch time.
            dispatched_at=func.coalesce(
                OutboundMessage.dispatched_at, OutboundMessage.authorized_at, func.now()
            ),
        )
    ).rowcount  # fmt: skip
    uncertain = session.scalar(select(func.count()).where(OutboundMessage.status == "uncertain"))
    return {"blocker_opened": opened, "marked": in_flight, "uncertain": uncertain}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tools.restore")
    commands = parser.add_subparsers(dest="command", required=True)
    loader = commands.add_parser("load", help="replace the database with a backup")
    loader.add_argument("backup", type=Path, help="the .dump.age file")
    loader.add_argument("--key", type=Path, required=True, help="the age private key file")
    commands.add_parser("mark", help="pause automation and mark in-flight sends after a restore")
    args = parser.parse_args(argv)
    if args.command == "load":
        try:
            load(args.backup, args.key)
        except RestoreError as exc:
            print(f"Restore failed, the database is unchanged: {exc}", file=sys.stderr)
            return 1
        print(f"Restored {args.backup.name}. Next: run the migrations, then `restore mark`.")
        return 0
    with transaction() as session:
        result = mark(session)
    state = "opened" if result["blocker_opened"] else "was already active"
    print(f"RESTORED blocker {state}. Automated replies are stopped.")
    print(
        f"{result['marked']} in-flight sends marked uncertain; {result['uncertain']} uncertain "
        "in all. Staff get each of those conversations in the Human queue."
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
