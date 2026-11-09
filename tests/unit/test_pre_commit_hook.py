"""The pre-commit hook blocks commits on main, runs make check elsewhere, and allows merges."""

import shutil
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).parents[2] / ".githooks" / "pre-commit"


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo,
        check=check,
        capture_output=True,
        text=True,
    )


def commit(repo: Path, name: str) -> subprocess.CompletedProcess:
    (repo / name).write_text(name)
    git(repo, "add", name)
    return git(repo, "commit", "-m", name, check=False)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "Makefile").write_text("check:\n\t@test ! -e broken\n")
    git(tmp_path, "add", "Makefile")
    git(tmp_path, "commit", "-q", "-m", "init")  # before the hook is enabled
    (tmp_path / ".githooks").mkdir()
    shutil.copy(HOOK, tmp_path / ".githooks")
    git(tmp_path, "config", "core.hooksPath", ".githooks")
    return tmp_path


def test_commit_on_main_rejected(repo):
    result = commit(repo, "a.txt")
    assert result.returncode != 0
    assert "no direct commits to main" in result.stderr


def test_commit_on_branch_runs_make_check(repo):
    git(repo, "switch", "-q", "-c", "stage/s1-test")
    assert commit(repo, "a.txt").returncode == 0
    assert commit(repo, "broken").returncode != 0  # make check fails


def test_no_ff_merge_into_main_allowed(repo):
    git(repo, "switch", "-q", "-c", "stage/s1-test")
    assert commit(repo, "a.txt").returncode == 0
    git(repo, "switch", "-q", "main")
    merge = git(repo, "merge", "--no-ff", "-m", "merge", "stage/s1-test", check=False)
    assert merge.returncode == 0, merge.stderr
    assert (repo / "a.txt").exists()
