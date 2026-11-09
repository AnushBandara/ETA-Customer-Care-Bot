import shutil
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "dev-secrets.sh"
NAMES = ("pg_password", "redis_password")


def run(root: Path, env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        ["bash", str(root / "scripts" / "dev-secrets.sh")],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout


def test_openssl_failure_writes_nothing(tmp_path):
    (tmp_path / "scripts").mkdir()
    shutil.copy(SCRIPT, tmp_path / "scripts")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "openssl").write_text("#!/bin/sh\nexit 1\n")
    (fake_bin / "openssl").chmod(0o755)

    env = {"PATH": f"{fake_bin}:/usr/bin:/bin"}
    with pytest.raises(subprocess.CalledProcessError):
        run(tmp_path, env)
    assert not (tmp_path / "secrets" / "pg_password.txt").exists()


def test_creates_private_hex_passwords_once(tmp_path):
    (tmp_path / "scripts").mkdir()
    shutil.copy(SCRIPT, tmp_path / "scripts")

    out = run(tmp_path)
    files = [tmp_path / "secrets" / f"{name}.txt" for name in NAMES]
    first = [f.read_text() for f in files]
    for f, value in zip(files, first, strict=True):
        assert f"created secrets/{f.name}" in out
        assert len(value) == 48 and int(value, 16) >= 0  # 24 random bytes, hex, no newline
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert first[0] != first[1]

    assert run(tmp_path) == ""  # second run creates nothing
    assert [f.read_text() for f in files] == first


def test_replaces_only_empty_file(tmp_path):
    (tmp_path / "scripts").mkdir()
    shutil.copy(SCRIPT, tmp_path / "scripts")
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "pg_password.txt").write_text("")
    (tmp_path / "secrets" / "redis_password.txt").write_text("keep-me")

    out = run(tmp_path)
    assert "pg_password.txt" in out and "redis_password.txt" not in out
    assert (tmp_path / "secrets" / "redis_password.txt").read_text() == "keep-me"
