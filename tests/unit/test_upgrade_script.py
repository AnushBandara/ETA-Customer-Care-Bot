"""scripts/upgrade.sh with stand-in git, docker, and curl (plan S16.6). Each case checks
what the script printed, its exit code, and which versions it started.

scripts/upgrade.ps1 has the same steps; it was checked the same way by hand in a PowerShell
container (backlog entry 28), since CI has no PowerShell.
"""

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "upgrade.sh"

GIT = """#!/bin/bash
echo "git $*" >> "$LOG"
case "$*" in
  "rev-parse -q --verify refs/tags/release-x") exit 0;;
  rev-parse\\ -q*) exit 1;;
  "rev-parse HEAD") echo oldsha;;
  status*) [ -n "$DIRTY" ] && echo " M app/x.py";;
esac
exit 0
"""
DOCKER = """#!/bin/bash
echo "docker $*" >> "$LOG"
case "$*" in
  *app.ops.backup*) [ -n "$BACKUP_FAIL" ] && { echo "Backup failed: no key"; exit 1; } ;;
  *app.ops.smoke*)
    n=$(cat "$LOG.smokes" 2>/dev/null || echo 0); echo $((n + 1)) > "$LOG.smokes"
    [ -n "$SMOKE_FAIL" ] && [ "$n" -lt "$SMOKE_FAIL" ] && { echo "FAIL webhook"; exit 1; } ;;
  "compose config --services") printf 'postgres\\nmigrate\\nwebhook\\n' ;;
  *"--no-deps postgres"*) [ -n "$ROLLBACK_UP_FAIL" ] && exit 1 ;;
esac
exit 0
"""


@pytest.fixture
def run(tmp_path):
    (tmp_path / "scripts").mkdir()
    shutil.copy(SCRIPT, tmp_path / "scripts" / "upgrade.sh")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("git", GIT), ("docker", DOCKER), ("curl", "#!/bin/bash\nexit 0\n")):
        path = bin_dir / name
        path.write_text(body)
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "log"

    def run(tag="release-x", **env):
        log.write_text("")
        result = subprocess.run(  # noqa: S603
            ["bash", str(tmp_path / "scripts" / "upgrade.sh"), tag],  # noqa: S607
            capture_output=True, text=True, check=False,
            env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "LOG": str(log),
                 **env},
        )  # fmt: skip
        started = [line for line in log.read_text().splitlines() if "checkout" in line
                   or "compose up" in line]  # fmt: skip
        return result.returncode, result.stdout + result.stderr, started

    return run


def test_upgrade(run):
    code, out, started = run()
    assert code == 0 and "4/4 Upgrade to release-x done." in out
    assert started == ["git checkout -q release-x", "docker compose up -d --build --wait"]


def test_unknown_tag_or_local_changes_change_nothing(run):
    code, out, started = run("release-nope")
    assert (code, started) == (1, []) and "No release tag release-nope." in out
    code, out, started = run(DIRTY="1")
    assert (code, started) == (1, []) and "local changes" in out


def test_a_failed_backup_stops_before_switching(run):
    code, out, started = run(BACKUP_FAIL="1")
    assert (code, started) == (1, []) and "Backup failed: no key" in out


def test_failed_checks_roll_back_without_migrating(run):
    code, out, started = run(SMOKE_FAIL="1")
    assert code == 1 and "Rolled back. The old version is running." in out
    assert started == [
        "git checkout -q release-x", "docker compose up -d --build --wait",
        "git checkout -q oldsha", "docker compose up -d --build --wait --no-deps postgres webhook",
    ]  # fmt: skip


@pytest.mark.parametrize("env", [{"SMOKE_FAIL": "2"}, {"SMOKE_FAIL": "1", "ROLLBACK_UP_FAIL": "1"}])
def test_a_failed_rollback_points_to_restore(run, env):
    code, out, _ = run(**env)
    assert code == 1 and "Follow 'Restore' in Docs/runbook.md." in out


def test_the_pre_upgrade_backup_is_labelled(run, tmp_path):
    run()
    assert "app.ops.backup --label pre-upgrade" in (tmp_path / "log").read_text()
