"""Smoke check after an install or upgrade (plan S16.6). Run inside the Compose network:

  docker compose run --rm --no-deps migrate python -m app.ops.smoke

The dashboard's /healthz must answer 200 (database reachable, schema at the newest
migration), and the webhook must refuse a challenge without the verify token (403), which
shows it is up without sending it anything real. Each check is retried for up to a minute,
since services take a few seconds to start. Exit code 0 when all pass. The upgrade scripts
also check Caddy from the host.
"""

import sys
import time
from collections.abc import Callable

import httpx

CHECKS = (
    ("dashboard health", "http://dashboard:8000/healthz", 200),
    ("webhook", "http://webhook:8001/webhooks/meta", 403),
)
WAIT = 60.0
PAUSE = 2.0


def status(url: str) -> int | str:
    try:
        return httpx.get(url, timeout=5).status_code
    except httpx.HTTPError as exc:
        return type(exc).__name__


def run(
    checks=CHECKS, wait: float | None = None, sleep: Callable[[float], None] = time.sleep
) -> list[str]:
    """Problems found; empty when every check passes. Each check gets its own wait, so a
    slow first service never leaves the next one a single try."""
    problems = []
    for name, url, expected in checks:
        deadline = time.monotonic() + (WAIT if wait is None else wait)
        while (got := status(url)) != expected and time.monotonic() < deadline:
            sleep(PAUSE)
        if got != expected:
            problems.append(f"{name}: expected {expected}, got {got}")
    return problems


def main() -> int:
    problems = run()
    for problem in problems:
        print(f"FAIL {problem}", file=sys.stderr)
    if not problems:
        print("Smoke check passed.")
    return 1 if problems else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
