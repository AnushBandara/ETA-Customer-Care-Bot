#!/usr/bin/env bash
# T17 queue resilience against the test stack (plan S18.3): kills a worker mid-work,
# flushes Redis, and pauses PostgreSQL, then checks no reply is lost or sent twice.
set -euo pipefail
cd "$(dirname "$0")/.."
make stack-up
status=0
ACCEPTANCE=1 uv run --locked pytest -q tests/acceptance/test_chaos.py || status=$?
make stack-down
exit $status
