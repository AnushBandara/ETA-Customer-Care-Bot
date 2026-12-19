"""The log scrub hides the Telegram bot token, which the Bot API puts in every address
(design §32.3). The whole-flow check is tests/integration/test_logging.py."""

import pytest

from app.logging import REDACTED, redact

TOKEN = "1234567890:AAExampleExampleExampleExampleExam"  # made-up shape of a bot token


@pytest.mark.parametrize(
    "line",
    [
        f"POST https://api.telegram.org/bot{TOKEN}/sendMessage failed",
        f"url=https://api.telegram.org/bot{TOKEN}/readBusinessMessage?x=1",
        f"token {TOKEN} refused",
    ],
)
def test_bot_token_never_survives(line):
    cleaned = redact(line)
    assert TOKEN not in cleaned
    assert "AAExampleExampleExampleExampleExam" not in cleaned
    assert REDACTED in cleaned


def test_webhook_secret_is_redacted():
    secret = "0f" * 32  # 64 hex characters, like secrets/telegram_webhook_secret.txt
    assert secret not in redact(f"secret header {secret} wrong")
