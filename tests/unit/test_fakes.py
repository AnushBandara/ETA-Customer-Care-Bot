"""The fake services, the server fixture, and the webhook builders behave as documented."""

import hashlib
import hmac
import json
import threading
import time

import httpx
import pytest
from fastapi import FastAPI, Request

from tests.support import webhook
from tests.support.servers import serve

V = "/v23.0"


def send(fake, psid="u1", text="hello", metadata="ob:1", timeout=5.0) -> httpx.Response:
    body = {
        "recipient": {"id": psid},
        "messaging_type": "RESPONSE",
        "message": {"text": text, "metadata": metadata},
    }
    return httpx.post(
        f"{fake.url}{V}/me/messages",
        json=body,
        headers={"Authorization": "Bearer page-token"},
        timeout=timeout,
    )


# --- Meta -------------------------------------------------------------------------------


def test_meta_send_records_call_and_returns_mid(fake_meta):
    response = send(fake_meta)
    assert response.status_code == 200
    assert response.json()["recipient_id"] == "u1"
    assert response.json()["message_id"].startswith("m_sent_")
    (call,) = fake_meta.calls("/me/messages")
    assert call["method"] == "POST"
    assert call["headers"]["authorization"] == "Bearer page-token"
    assert call["body"]["message"]["metadata"] == "ob:1"


def test_meta_scripted_error_is_used_once(fake_meta):
    fake_meta.script({"code": 10, "subcode": 2018278, "message": "Outside window"})
    first, second = send(fake_meta), send(fake_meta)
    assert first.status_code == 400
    assert first.json()["error"] == {
        "message": "Outside window",
        "type": "OAuthException",
        "code": 10,
        "error_subcode": 2018278,
        "fbtrace_id": "fake",
    }
    assert second.status_code == 200
    assert len(fake_meta.calls()) == 2


def test_meta_script_path_filter_and_5xx(fake_meta):
    fake_meta.script({"path": "/custom_labels", "status": 500})
    assert send(fake_meta).status_code == 200  # the step waits for a labels call
    response = httpx.get(f"{fake_meta.url}{V}/me/custom_labels")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == 2


def test_meta_raw_status_and_body(fake_meta):
    fake_meta.script({"status": 503, "body": {"anything": True}})
    response = send(fake_meta)
    assert (response.status_code, response.json()) == (503, {"anything": True})


def test_meta_delay_and_timeout(fake_meta):
    fake_meta.script({"delay": 0.2}, {"timeout": True})
    started = time.monotonic()
    assert send(fake_meta).status_code == 200
    assert time.monotonic() - started >= 0.2
    with pytest.raises(httpx.ReadTimeout):
        send(fake_meta, timeout=0.3)


def test_meta_profile(fake_meta):
    fake_meta.configure(profiles={"u1": "Asha"})
    named = httpx.get(f"{fake_meta.url}{V}/u1", params={"fields": "first_name"}).json()
    unnamed = httpx.get(f"{fake_meta.url}{V}/u2", params={"fields": "first_name"}).json()
    assert named == {"id": "u1", "first_name": "Asha"}
    assert unnamed == {"id": "u2"}


def test_meta_labels_create_list_assign_remove(fake_meta):
    fake_meta.configure(labels=["Staff label"])
    base = f"{fake_meta.url}{V}"
    created = httpx.post(f"{base}/me/custom_labels", json={"page_label_name": "Human Needed"})
    label_id = created.json()["id"]
    names = {d["page_label_name"] for d in httpx.get(f"{base}/me/custom_labels").json()["data"]}
    assert names == {"Staff label", "Human Needed"}

    assert httpx.post(f"{base}/{label_id}/label", json={"user": "u1"}).json() == {"success": True}
    assert fake_meta.state()["assigned"] == [[label_id, "u1"]]
    httpx.delete(f"{base}/{label_id}/label", params={"user": "u1"}).raise_for_status()
    assert fake_meta.state()["assigned"] == []

    unknown = httpx.post(f"{base}/label_999/label", json={"user": "u1"})
    assert unknown.status_code == 400
    assert unknown.json()["error"]["code"] == 100


def test_meta_messenger_profile(fake_meta):
    body = {"get_started": {"payload": "GET_STARTED"}}
    response = httpx.post(f"{fake_meta.url}{V}/me/messenger_profile", json=body)
    assert response.json() == {"result": "success"}
    assert fake_meta.state()["messenger_profile"] == body


def test_meta_reset_clears_state(fake_meta):
    fake_meta.configure(labels=["X"], profiles={"u1": "Asha"})
    fake_meta.script({"code": 4})
    send(fake_meta)
    fake_meta.reset()
    assert fake_meta.calls() == []
    assert fake_meta.state()["labels"] == {}
    assert send(fake_meta).status_code == 200


def test_meta_echo_is_signed_and_carries_metadata(fake_meta):
    received: list[tuple[bytes, dict]] = []
    arrived = threading.Event()
    receiver = FastAPI()

    @receiver.post("/webhooks/meta")
    async def hook(request: Request):
        received.append((await request.body(), dict(request.headers)))
        arrived.set()
        return {}

    with serve(receiver) as url:
        fake_meta.configure(echo_url=f"{url}/webhooks/meta")
        mid = send(fake_meta, psid="u7", text="hi there", metadata="ob:42").json()["message_id"]
        assert arrived.wait(5)

    raw, headers = received[0]
    assert headers["x-hub-signature-256"] == webhook.sign(raw)
    item = json.loads(raw)["entry"][0]["messaging"][0]
    assert item["sender"]["id"] == webhook.TEST_PAGE_ID
    assert item["recipient"]["id"] == "u7"
    assert item["message"] == {
        "is_echo": True,
        "app_id": int(webhook.TEST_APP_ID),
        "mid": mid,
        "text": "hi there",
        "metadata": "ob:42",
    }


def test_meta_sender_action_gets_no_message_id_and_no_echo(fake_meta):
    received = threading.Event()
    receiver = FastAPI()

    @receiver.post("/hook")
    async def hook():
        received.set()
        return {}

    with serve(receiver) as url:
        fake_meta.configure(echo_url=f"{url}/hook")
        body = {"recipient": {"id": "u1"}, "sender_action": "typing_on"}
        response = httpx.post(f"{fake_meta.url}{V}/me/messages", json=body)
        assert response.json() == {"recipient_id": "u1"}
        assert not received.wait(0.3)


def test_meta_mids_stay_unique_across_resets(fake_meta):
    first = send(fake_meta).json()["message_id"]
    fake_meta.reset()
    assert send(fake_meta).json()["message_id"] != first


def test_script_success_status_only_delays_and_body_defaults_to_200(fake_meta):
    fake_meta.script({"status": 200, "delay": 0.05}, {"body": {"exact": 1}})
    assert "message_id" in send(fake_meta).json()
    response = send(fake_meta)
    assert (response.status_code, response.json()) == (200, {"exact": 1})


@pytest.mark.parametrize(
    ("fake_name", "path"),
    [
        ("fake_meta", f"{V}/me/messages"),
        ("fake_meta", f"{V}/me/custom_labels"),
        ("fake_gateway", "/v1/chat/completions"),
        ("fake_telegram", "/botT/sendMessage"),
    ],
)
def test_non_object_body_is_rejected_with_400(request, fake_name, path):
    fake = request.getfixturevalue(fake_name)
    assert httpx.post(f"{fake.url}{path}", content=b"[1, 2]").status_code == 400
    assert httpx.post(f"{fake.url}{path}", content=b"not json").status_code == 400


# --- AI Gateway ---------------------------------------------------------------------------


def complete(fake, **body) -> httpx.Response:
    request = {"model": "test/model", "messages": [{"role": "user", "content": "{}"}], **body}
    return httpx.post(f"{fake.url}/v1/chat/completions", json=request, timeout=5)


def test_gateway_scripted_selection_with_usage_and_cost(fake_gateway):
    fake_gateway.script(
        {"language": "si", "choice": "SEND_LINK", "suitability": "high", "cost": 0.00042}
    )
    data = complete(fake_gateway).json()
    assert data["object"] == "chat.completion"
    assert data["model"] == "test/model"
    content = json.loads(data["choices"][0]["message"]["content"])
    assert content == {"language": "si", "choice": "SEND_LINK", "suitability": "high"}
    assert data["usage"] == {
        "prompt_tokens": 300,
        "completion_tokens": 20,
        "total_tokens": 320,
        "cost": 0.00042,
    }
    assert fake_gateway.calls()[0]["body"]["messages"][0]["content"] == "{}"


def test_gateway_default_is_handoff(fake_gateway):
    content = complete(fake_gateway).json()["choices"][0]["message"]["content"]
    assert json.loads(content) == {"language": "en", "choice": "HANDOFF", "suitability": "low"}


def test_gateway_errors_and_malformed_output(fake_gateway):
    fake_gateway.script({"status": 402}, {"status": 500, "body": {}}, {"content": "not json"})
    budget = complete(fake_gateway)
    assert budget.status_code == 402
    assert budget.json()["error"]["type"] == "insufficient_funds"
    assert complete(fake_gateway).status_code == 500
    assert complete(fake_gateway).json()["choices"][0]["message"]["content"] == "not json"


def test_gateway_timeout(fake_gateway):
    fake_gateway.script({"timeout": True})
    with pytest.raises(httpx.ReadTimeout):
        httpx.post(f"{fake_gateway.url}/v1/chat/completions", json={}, timeout=0.3)


# --- Telegram -----------------------------------------------------------------------------


def test_telegram_records_message(fake_telegram):
    response = httpx.post(
        f"{fake_telegram.url}/bottoken123/sendMessage",
        json={"chat_id": "-100", "text": "ALERT webhook_silent"},
    )
    assert response.json()["ok"] is True
    (call,) = fake_telegram.calls("/sendMessage")
    assert call["path"] == "/bottoken123/sendMessage"
    assert call["body"] == {"chat_id": "-100", "text": "ALERT webhook_silent"}


def test_telegram_scripted_rate_limit(fake_telegram):
    fake_telegram.script({"status": 429, "description": "Too Many Requests", "retry_after": 5})
    response = httpx.post(f"{fake_telegram.url}/botT/sendMessage", json={"chat_id": "1"})
    assert response.status_code == 429
    assert response.json() == {
        "ok": False,
        "error_code": 429,
        "description": "Too Many Requests",
        "parameters": {"retry_after": 5},
    }


def test_telegram_raw_response(fake_telegram):
    fake_telegram.script({"status": 502, "body": {"raw": 1}})
    response = httpx.post(f"{fake_telegram.url}/botT/sendMessage", json={})
    assert (response.status_code, response.json()) == (502, {"raw": 1})


# --- Webhook builders ---------------------------------------------------------------------


def test_sign_matches_hmac_sha256():
    raw = b'{"object":"page"}'
    expected = hmac.new(b"s3cret", raw, hashlib.sha256).hexdigest()
    assert webhook.sign(raw, "s3cret") == f"sha256={expected}"


def test_signed_returns_body_and_headers():
    body = webhook.event(webhook.text("u1", "ආයුබෝවන්"))
    raw, headers = webhook.signed(body)
    assert json.loads(raw) == body
    assert "ආයුබෝවන්".encode() in raw  # UTF-8, not \u escapes
    assert headers["X-Hub-Signature-256"] == webhook.sign(raw)


def test_inbound_builders():
    assert webhook.text("u1", "old", ts=0)["timestamp"] == 0
    text = webhook.text("u1", "hi", ts=123)
    assert text["sender"] == {"id": "u1"}
    assert text["recipient"] == {"id": webhook.TEST_PAGE_ID}
    assert text["timestamp"] == 123
    assert text["message"]["text"] == "hi"

    qr = webhook.quick_reply("u1", "BTN:yes", "Yes")
    assert qr["message"]["quick_reply"] == {"payload": "BTN:yes"}

    assert "mid" in webhook.postback("u1", "GET_STARTED")["postback"]
    assert "mid" not in webhook.postback("u1", "GET_STARTED", mid=False)["postback"]

    media = webhook.attachment("u1", ("image", "audio"))
    assert [a["type"] for a in media["message"]["attachments"]] == ["image", "audio"]
    assert "text" not in media["message"]
    assert webhook.attachment("u1", body="see this")["message"]["text"] == "see this"

    ref = webhook.referral("u1")["referral"]
    assert ref["source"] == "ADS" and ref["ad_id"]


def test_echo_builders_and_event():
    bot = webhook.bot_echo("u1", "reply", "ob:3")
    assert bot["sender"] == {"id": webhook.TEST_PAGE_ID}
    assert bot["recipient"] == {"id": "u1"}
    assert bot["message"]["app_id"] == int(webhook.TEST_APP_ID)
    assert bot["message"]["metadata"] == "ob:3"

    staff = webhook.staff_echo("u1", "staff reply")
    assert staff["message"]["app_id"] == int(webhook.INBOX_APP_ID)
    assert "metadata" not in staff["message"]

    body = webhook.event(bot, staff)
    assert body["object"] == "page"
    assert body["entry"][0]["id"] == webhook.TEST_PAGE_ID
    assert len(body["entry"][0]["messaging"]) == 2
    assert bot["message"]["mid"] != staff["message"]["mid"]


def test_serve_any_app():
    app = FastAPI()

    @app.get("/ping")
    def ping():
        return {"pong": True}

    with serve(app) as url:
        assert httpx.get(f"{url}/ping").json() == {"pong": True}
    with pytest.raises(httpx.ConnectError):
        httpx.get(f"{url}/ping", timeout=1)


def test_telegram_customer_bot_methods(fake_telegram):
    base = f"{fake_telegram.url}/botT"
    photo = httpx.post(f"{base}/sendPhoto", data={"chat_id": "5", "business_connection_id": "c"},
                       files={"photo": ("a.jpg", b"jpeg")}).json()  # fmt: skip
    file_id = photo["result"]["photo"][0]["file_id"]
    again = httpx.post(f"{base}/sendPhoto", json={"chat_id": "5", "photo": file_id}).json()
    assert again["result"]["photo"][0]["file_id"] == file_id
    voice = httpx.post(f"{base}/sendVoice", json={"chat_id": "5", "voice": "v1"}).json()
    assert voice["result"]["voice"] == {"file_id": "v1"}
    upload = fake_telegram.calls("/sendPhoto")[0]["body"]
    assert upload == {"chat_id": "5", "business_connection_id": "c",
                      "photo": {"filename": "a.jpg", "size": 4}}  # fmt: skip
    read = httpx.post(f"{base}/readBusinessMessage", json={"chat_id": 5, "message_id": 1})
    assert read.json() == {"ok": True, "result": True}
    info = httpx.post(f"{base}/getWebhookInfo", json={}).json()
    assert info["result"]["pending_update_count"] == 0
    assert httpx.post(f"{base}/unknownMethod", json={}).status_code == 404
