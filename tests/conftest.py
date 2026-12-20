"""Point every test at the test stack (docker-compose.test.yml), never at dev or prod data.

Set before any app module reads settings. Values are forced, not defaulted, so a shell
that exports real URLs cannot leak into a test run.
"""

import os

from tests.support.telegram import TEST_BOT_TOKEN, TEST_WEBHOOK_SECRET
from tests.support.webhook import TEST_APP_ID, TEST_APP_SECRET, TEST_PAGE_ID

TEST_VERIFY_TOKEN = "test-verify-token"

TEST_ENV = {
    "APP_ENV": "test",
    "MODE": "rules_only",
    "DATABASE_URL": "postgresql+psycopg://eta:test@127.0.0.1:55442/eta",
    "REDIS_URL": "redis://:test@127.0.0.1:56379/0",
    # The fake Meta app and Page (tests/support/webhook.py), never real credentials.
    "META_APP_ID": TEST_APP_ID,
    "META_APP_SECRET": TEST_APP_SECRET,
    "META_PAGE_ID": TEST_PAGE_ID,
    "META_VERIFY_TOKEN": TEST_VERIFY_TOKEN,
    "META_PAGE_ACCESS_TOKEN": "test-page-token",
    # A fixed Fernet key for Page tokens (design §26.2), never a real one.
    "PAGE_TOKEN_KEY": "dGVzdC1wYWdlLXRva2VuLWtleS0zMi1ieXRlcy1vayE=",
    "GRAPH_API_VERSION": "v23.0",
    "IGNORED_ECHO_APP_IDS": "",
    # The fake customer bot (tests/support/telegram.py), so the Telegram path is on.
    "TELEGRAM_CUSTOMER_BOT_TOKEN": TEST_BOT_TOKEN,
    "TELEGRAM_WEBHOOK_SECRET": TEST_WEBHOOK_SECRET,
    # The fake browser bridge (design §33), so its endpoints are on.
    "FBWEB_SECRET": "test-fbweb-secret",
}

os.environ.update(TEST_ENV)

# Fixtures for the fake Meta, AI Gateway, and Telegram servers, started on first use.
pytest_plugins = ["tests.support.servers"]
