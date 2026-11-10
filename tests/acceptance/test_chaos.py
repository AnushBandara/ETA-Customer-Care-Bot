"""T17 queue resilience (plan S18.3): break things while replies are in flight, then check
that no acknowledged turn is lost and no reply is sent twice. Run alone with
`scripts/chaos.sh`; `make acceptance` runs it too.

The test database lives in tmpfs, so a restart would wipe it: the database outage is a
`docker compose pause` of a few seconds instead of a restart.
"""

import subprocess
import time

from tests.acceptance.conftest import busy, post, sends, wait
from tests.support import webhook as wh
from tests.support.flow import open_handoff_reasons

PSIDS = [f"acc-chaos-{n}" for n in range(20)]


def compose(*args: str) -> None:
    subprocess.run(  # noqa: S603
        ["docker", "compose", "-f", "docker-compose.test.yml", "--profile", "stack", *args],  # noqa: S607
        check=True, capture_output=True,
    )  # fmt: skip


def test_t17_no_lost_or_duplicate_replies_through_kills_flushes_and_outages():
    for psid in PSIDS:
        assert post(wh.text(psid, "plain please")).status_code == 200
    time.sleep(1.7)  # past the debounce: decides are starting
    compose("kill", "worker-fast")  # mid-decide or mid-send
    compose("exec", "-T", "redis", "redis-cli", "-a", "test", "--no-auth-warning", "FLUSHALL")
    compose("pause", "postgres")
    time.sleep(5)
    compose("unpause", "postgres")
    compose("up", "-d", "--no-deps", "worker-fast")
    # The sweeper republishes every pending job from PostgreSQL (design §8.4).
    # A killed worker's claims expire after 90 s, then wait for the next sweep.
    wait(lambda: busy() == 0, timeout=240, what="recovery")
    for psid in PSIDS:
        sent = len(sends(psid))
        assert sent <= 1, f"{psid} got {sent} replies"
        assert sent == 1 or open_handoff_reasons(psid), f"{psid} was lost"
