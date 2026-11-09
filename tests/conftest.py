"""Point every test at the test stack (docker-compose.test.yml), never at dev or prod data.

Set before any app module reads settings. Values are forced, not defaulted, so a shell
that exports real URLs cannot leak into a test run.
"""

import os

TEST_ENV = {
    "APP_ENV": "test",
    "MODE": "rules_only",
    "DATABASE_URL": "postgresql+psycopg://eta:test@127.0.0.1:55432/eta",
    "REDIS_URL": "redis://:test@127.0.0.1:56379/0",
}

os.environ.update(TEST_ENV)

# Fixtures for the fake Meta, AI Gateway, and Telegram servers, started on first use.
pytest_plugins = ["tests.support.servers"]
