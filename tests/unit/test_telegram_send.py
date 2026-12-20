"""The customer bot's send rules without a network (design §32.6, plan S28.5)."""

import httpx
import pytest

from app.messages.media import GIF, JPEG, M4A, MP3, MP4, PNG
from app.meta import errors
from app.telegram import client as tg_client
from app.telegram import errors as tg_errors


def answer(status: int, body=None) -> httpx.Response:
    return httpx.Response(status, json=body) if body is not None else httpx.Response(status)


def failed(code: int, description: str = "x", **parameters) -> httpx.Response:
    body = {"ok": False, "error_code": code, "description": description}
    if parameters:
        body["parameters"] = parameters
    return answer(code, body)


CONNECTION = "business_connection"


@pytest.mark.parametrize(
    ("response", "kind", "reason"),
    [
        (answer(200, {"ok": True, "result": {"message_id": 5}}), errors.OK, "ok"),
        (failed(429, retry_after=7), errors.RETRYABLE, "rate_limit"),
        (failed(401, "Unauthorized"), errors.AUTH, "token_invalid"),
        (failed(403, "Forbidden"), errors.PERMISSION, CONNECTION),
        (failed(400, "Bad Request: BUSINESS_CONNECTION_INVALID"), errors.PERMISSION, CONNECTION),
        (failed(400, "Bad Request: not enough rights to send"), errors.PERMISSION, CONNECTION),
        (failed(400, "Bad Request: wrong file identifier"), errors.PERMANENT, "file_refused"),
        (failed(400, "Bad Request: chat not found"), errors.PERMANENT, "http_400"),
        (failed(500), errors.UNCERTAIN, "http_500"),
        (answer(502), errors.UNCERTAIN, "http_502"),  # not JSON
        (answer(200, {"ok": False}), errors.UNCERTAIN, "http_200"),
        (answer(200, ["odd"]), errors.UNCERTAIN, "http_200"),
    ],
)
def test_classify(response, kind, reason):
    outcome = tg_errors.classify(response)
    assert (outcome.kind, outcome.reason) == (kind, reason)


def test_a_throttle_keeps_the_wait():
    assert tg_errors.classify(failed(429, retry_after=7)).retry_after == 7
    assert tg_errors.classify(failed(429)).retry_after is None


def test_exceptions_follow_the_meta_rules():
    assert tg_errors.classify(httpx.ConnectError("x")).kind == errors.RETRYABLE
    assert tg_errors.classify(httpx.ReadTimeout("x")).kind == errors.UNCERTAIN


def test_buttons_become_one_inline_row_each():
    replies = [
        {"content_type": "text", "title": "A", "payload": "BTN:A"},
        {"content_type": "text", "title": "B", "payload": "BTN:B"},
    ]
    assert tg_client.keyboard(replies) == {
        "inline_keyboard": [
            [{"text": "A", "callback_data": "BTN:A"}],
            [{"text": "B", "callback_data": "BTN:B"}],
        ]
    }


def test_the_longest_button_id_fits_telegrams_64_bytes():
    assert len(f"BTN:{'X' * 50}".encode()) <= 64


def test_ids_from_answers():
    sizes = [{"file_id": "small"}, {"file_id": "large"}]
    photo = answer(200, {"ok": True, "result": {"message_id": 9, "photo": sizes}})
    assert tg_client.message_id(photo) == "9"
    assert tg_client.file_id(photo, "photo") == "large"
    voice = answer(200, {"ok": True, "result": {"message_id": 1, "voice": {"file_id": "v"}}})
    assert tg_client.file_id(voice, "voice") == "v"
    assert tg_client.message_id(answer(200, {"ok": True})) is None
    assert tg_client.file_id(voice, "photo") is None


def test_every_stored_file_type_has_a_method():
    for found in (JPEG, PNG, GIF, MP4, MP3, M4A):
        assert found.content_type in tg_client.METHODS
    assert tg_client.METHODS["audio/mp4"][0] == "sendVoice"  # plays as a voice note (S28.1)


def test_no_bot_token_means_not_ready(monkeypatch):
    class Off:
        telegram_customer_on = False

    monkeypatch.setattr(tg_client, "get_settings", lambda: Off())
    with pytest.raises(tg_client.NotReady) as raised:
        tg_client.client("tg:1")
    assert raised.value.outcome.kind == errors.AUTH


def test_one_http_client_per_bot_token(monkeypatch):
    from pydantic import SecretStr

    class Configured:
        telegram_base_url = "http://telegram.test/"
        telegram_customer_bot_token = SecretStr("1:a")

    settings = Configured()
    monkeypatch.setattr(tg_client, "get_settings", lambda: settings)
    monkeypatch.setattr(tg_client, "_kept", None)
    first = tg_client._http()
    assert tg_client._http() is first
    assert str(first.base_url) == "http://telegram.test/bot1:a/"
    settings.telegram_customer_bot_token = SecretStr("2:b")
    second = tg_client._http()
    assert second is not first and first.is_closed
    second.close()
