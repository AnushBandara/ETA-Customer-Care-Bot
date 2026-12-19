"""The webhook tool for the customer bot (design §32.3, plan S28.8)."""

import httpx
import pytest

from app.tools import telegram as tool
from tests.support import telegram as tg

URL = "https://hooks.example.test/webhooks/telegram"


@pytest.fixture
def fake(fake_telegram, monkeypatch):
    http = httpx.Client(base_url=f"{fake_telegram.url}/bot{tg.TEST_BOT_TOKEN}")
    monkeypatch.setattr(tool, "_http", lambda: http)
    yield fake_telegram
    http.close()


def test_set_webhook_sends_the_secret_and_the_business_updates(fake, capsys):
    assert tool.main(["set-webhook", "--url", URL]) == 0
    (call,) = fake.calls("/setWebhook")
    assert call["body"] == {
        "url": URL,
        "secret_token": tg.TEST_WEBHOOK_SECRET,
        "allowed_updates": tool.ALLOWED_UPDATES,
        "max_connections": 10,
    }
    out = capsys.readouterr()
    assert URL in out.out
    assert tg.TEST_WEBHOOK_SECRET not in out.out + out.err
    assert tg.TEST_BOT_TOKEN not in out.out + out.err


@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.example.test/webhooks/telegram",
        "https://hooks.example.test/webhooks/meta",
        "https:///webhooks/telegram",
    ],  # fmt: skip
)
def test_a_wrong_url_is_refused_before_any_call(fake, url, capsys):
    assert tool.main(["set-webhook", "--url", url]) == 1
    assert fake.calls("/setWebhook") == []
    assert "must be https://" in capsys.readouterr().err


def test_a_refusal_prints_only_the_codes(fake, capsys):
    fake.script({"path": "setWebhook", "status": 401, "description": "Unauthorized"})
    assert tool.main(["set-webhook", "--url", URL]) == 1
    assert "HTTP 401, code 401" in capsys.readouterr().err


def test_a_network_error_never_prints_the_url(monkeypatch, capsys):
    class Broken:
        def post(self, *args, **kwargs):
            raise httpx.ConnectError(f"cannot reach /bot{tg.TEST_BOT_TOKEN}/getWebhookInfo")

    monkeypatch.setattr(tool, "_http", Broken)
    assert tool.main(["info"]) == 1
    err = capsys.readouterr().err
    assert "ConnectError" in err and tg.TEST_BOT_TOKEN not in err


def test_info(fake, capsys):
    assert tool.main(["info"]) == 0
    out = capsys.readouterr().out
    assert "url: (none)" in out and "waiting updates: 0" in out


def test_info_shows_the_last_error(fake, capsys):
    result = {"url": URL, "pending_update_count": 3, "allowed_updates": ["business_message"],
              "last_error_date": 1766100000, "last_error_message": "Wrong response"}  # fmt: skip
    fake.script({"path": "getWebhookInfo", "body": {"ok": True, "result": result}})
    assert tool.main(["info"]) == 0
    out = capsys.readouterr().out
    assert "waiting updates: 3" in out and "last error: Wrong response" in out


def test_without_the_bot_settings_nothing_is_called(monkeypatch, capsys):
    class Off:
        telegram_customer_on = False

    monkeypatch.setattr(tool, "get_settings", lambda: Off())
    assert tool.main(["info"]) == 1
    assert "not set" in capsys.readouterr().err
