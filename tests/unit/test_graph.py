"""Graph client requests and error classification (plan S9.1, S9.2, design §12.4)."""

import httpx
import pytest
import respx

from app.meta import errors
from app.meta.graph import PROFILE_TIMEOUT, SEND_TIMEOUT, SUBSCRIBED_FIELDS, Graph, client_for

BASE = "https://graph.test"


@pytest.fixture
def client():
    return Graph(BASE, "v23.0", "tok", "PAGE1")


@respx.mock
def test_send_message(client):
    route = respx.post(f"{BASE}/v23.0/me/messages").mock(
        return_value=httpx.Response(200, json={"message_id": "m1"})
    )
    quick = [{"content_type": "text", "title": "A", "payload": "BTN:A"}]
    assert client.send_message("p1", "Hi", quick, "ob:7").json() == {"message_id": "m1"}
    request = route.calls.last.request
    assert request.headers["authorization"] == "Bearer tok"
    assert "tok" not in str(request.url)  # never in a URL that could reach a log
    assert request.extensions["timeout"]["read"] == SEND_TIMEOUT
    assert httpx.Response(200, content=request.content).json() == {
        "recipient": {"id": "p1"},
        "messaging_type": "RESPONSE",
        "message": {"text": "Hi", "metadata": "ob:7", "quick_replies": quick},
    }


@respx.mock
def test_send_without_quick_replies(client):
    route = respx.post(f"{BASE}/v23.0/me/messages").mock(return_value=httpx.Response(200))
    client.send_message("p1", "Hi", [], "ob:7")
    body = httpx.Response(200, content=route.calls.last.request.content).json()
    assert "quick_replies" not in body["message"]


@respx.mock
def test_profile_and_label_requests(client):
    profile = respx.get(f"{BASE}/v23.0/p1").mock(return_value=httpx.Response(200))
    labels = respx.get(f"{BASE}/v23.0/PAGE1/custom_labels").mock(return_value=httpx.Response(200))
    create = respx.post(f"{BASE}/v23.0/PAGE1/custom_labels").mock(return_value=httpx.Response(200))
    add = respx.post(f"{BASE}/v23.0/L1/label").mock(return_value=httpx.Response(200))
    remove = respx.delete(f"{BASE}/v23.0/L1/label").mock(return_value=httpx.Response(200))
    menu = respx.post(f"{BASE}/v23.0/me/messenger_profile").mock(return_value=httpx.Response(200))

    client.get_first_name("p1")
    client.list_labels()
    client.list_labels("cursor1")
    client.create_label("Human Needed")
    client.add_label("L1", "p1")
    client.remove_label("L1", "p1")
    client.set_messenger_profile({"get_started": {"payload": "GET_STARTED"}})

    assert profile.calls.last.request.url.params["fields"] == "first_name"
    assert profile.calls.last.request.extensions["timeout"]["read"] == PROFILE_TIMEOUT
    assert labels.calls[0].request.url.params["fields"] == "page_label_name"
    assert "after" not in labels.calls[0].request.url.params
    assert labels.calls[1].request.url.params["after"] == "cursor1"
    assert create.calls.last.request.content == b'{"page_label_name":"Human Needed"}'
    assert add.calls.last.request.content == b'{"user":"p1"}'
    assert remove.calls.last.request.url.params["user"] == "p1"
    assert menu.calls.last.request.content == b'{"get_started":{"payload":"GET_STARTED"}}'


def test_client_for_a_token_uses_the_settings():
    client = client_for("new-token", "PAGE9")
    assert str(client.client.base_url) == "https://graph.facebook.com/v23.0/"
    assert client.client.headers["authorization"] == "Bearer new-token"
    assert client.page_id == "PAGE9"
    assert client_for("t").page_id == "me"  # a token not saved yet: ask Meta which Page


@respx.mock
def test_whoami_subscribe_and_unsubscribe(client):
    me = respx.get(f"{BASE}/v23.0/me").mock(
        return_value=httpx.Response(200, json={"id": "PAGE1", "name": "Shop"})
    )
    sub = respx.post(f"{BASE}/v23.0/PAGE1/subscribed_apps").mock(
        return_value=httpx.Response(200, json={"success": True})
    )
    unsub = respx.delete(f"{BASE}/v23.0/PAGE1/subscribed_apps").mock(
        return_value=httpx.Response(200, json={"success": True})
    )
    assert client.whoami().json()["id"] == "PAGE1"
    assert me.calls.last.request.url.params["fields"] == "id,name"
    client.subscribe()
    body = httpx.Response(200, content=sub.calls.last.request.content).json()
    assert body == {"subscribed_fields": SUBSCRIBED_FIELDS}
    client.unsubscribe()
    assert unsub.called


# --- classify --------------------------------------------------------------------------------


def error(code, subcode=None, status=400):
    body = {"error": {"message": "x", "code": code}}
    if subcode is not None:
        body["error"]["error_subcode"] = subcode
    return httpx.Response(status, json=body)


@pytest.mark.parametrize(
    ("result", "kind", "reason"),
    [
        (httpx.Response(200, json={"message_id": "m"}), errors.OK, "ok"),
        (httpx.Response(204), errors.OK, "ok"),
        (httpx.Response(500), errors.UNCERTAIN, "http_500"),
        (httpx.Response(503, json={"error": {"code": 2}}), errors.UNCERTAIN, "http_503"),
        # A throttle or temporary failure is a definite rejection, even with a 5xx status.
        (error(4, status=503), errors.RETRYABLE, "rate_limit"),
        (error(1200, status=500), errors.RETRYABLE, "temporary"),
        (error(4), errors.RETRYABLE, "rate_limit"),
        (error(17), errors.RETRYABLE, "rate_limit"),
        (error(32), errors.RETRYABLE, "rate_limit"),
        (error(613), errors.RETRYABLE, "rate_limit"),
        (error("613"), errors.RETRYABLE, "rate_limit"),
        (error(1200), errors.RETRYABLE, "temporary"),
        (error(10, 2018278), errors.PERMANENT, "outside_window"),
        (error(551), errors.PERMANENT, "recipient_unavailable"),
        (error(2, 2018344), errors.PERMISSION, "label_terms_not_accepted"),
        (error(2), errors.PERMANENT, "http_400"),
        (error(190), errors.AUTH, "token_invalid"),
        (error(190, 463, status=401), errors.AUTH, "token_invalid"),
        (error(10), errors.PERMISSION, "permission"),
        (error(10, 1234), errors.PERMANENT, "policy_1234"),  # one recipient: no pause
        (error(200), errors.PERMISSION, "permission"),
        (error(299), errors.PERMISSION, "permission"),
        (error(300), errors.PERMANENT, "http_400"),
        (error(100), errors.PERMANENT, "http_400"),
        (httpx.Response(400, text="not json"), errors.PERMANENT, "http_400"),
        (httpx.Response(403, json={"error": "x"}), errors.PERMANENT, "http_403"),
        (httpx.Response(404, json=[]), errors.PERMANENT, "http_404"),
        (httpx.Response(400, json={"error": {"code": "x"}}), errors.PERMANENT, "http_400"),
    ],
)
def test_classify_response(result, kind, reason):
    outcome = errors.classify(result)
    assert (outcome.kind, outcome.reason) == (kind, reason)


def test_classify_keeps_codes():
    outcome = errors.classify(error(10, 2018278))
    assert (outcome.code, outcome.subcode) == (10, 2018278)


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (httpx.ConnectError("refused"), errors.RETRYABLE),
        (httpx.ConnectTimeout("slow"), errors.RETRYABLE),
        (httpx.PoolTimeout("busy"), errors.RETRYABLE),
        (httpx.ReadTimeout("slow"), errors.UNCERTAIN),
        (httpx.WriteTimeout("slow"), errors.UNCERTAIN),
        (httpx.ReadError("reset"), errors.UNCERTAIN),
        (httpx.RemoteProtocolError("broken"), errors.UNCERTAIN),
        (RuntimeError("other"), errors.UNCERTAIN),
    ],
)
def test_classify_exception(exc, kind):
    outcome = errors.classify(exc)
    assert outcome.kind == kind
    assert outcome.reason == ("connect" if kind == errors.RETRYABLE else type(exc).__name__)
