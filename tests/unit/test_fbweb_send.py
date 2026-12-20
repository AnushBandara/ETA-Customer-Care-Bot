"""The send job picks the bridge for browser Pages (design §33, plan §5)."""

from app.fbweb import client as fbweb_client
from app.meta import errors
from app.sending import dispatch
from app.sending.authorize import Dispatch

PAGE = "fbweb:1078683011987726"
BUTTONS = [{"title": "Yes", "payload": "BTN:y"}]


def ready(parts=None):
    return Dispatch(1, PAGE, "2001", "Hi", BUTTONS, "ob:1", parts)


def test_whole_reply_and_bubbles_go_to_the_bridge(monkeypatch):
    calls = []
    ok = (errors.Outcome(errors.OK, "ok"), "mid.$x")
    monkeypatch.setattr(fbweb_client, "send_text", lambda *a: calls.append(("text", a)) or ok)
    monkeypatch.setattr(fbweb_client, "send_file", lambda *a: calls.append(("file", a)) or ok)
    assert dispatch.send(ready()) == ok
    parts = [{"type": "file", "media_id": 7, "kind": "image"}, {"type": "text", "text": "T"}]
    dispatch.send(ready(parts), 0)
    dispatch.send(ready(parts), 1)
    assert calls[0] == ("text", (PAGE, None, "2001", "Hi", BUTTONS))
    assert calls[1] == ("file", (PAGE, None, "2001", 7, "image", None))  # not last: no list
    assert calls[2] == ("text", (PAGE, None, "2001", "T", BUTTONS))


def test_numbered_list():
    assert fbweb_client.with_list("Hi", None) == "Hi"
    assert fbweb_client.with_list("", BUTTONS) == "1. Yes"
    assert fbweb_client.with_list("Hi", BUTTONS) == "Hi\n\n1. Yes"
