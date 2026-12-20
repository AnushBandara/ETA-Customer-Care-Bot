"""A browser Page's reply with files (design §33, S30.10 review): each bubble may take 40 s
in the bridge, so each one gets its own run of the send job, and a crash never resends."""

import pytest
from fastapi.testclient import TestClient

from app.fbweb import client as fbweb_client
from app.jobs import tasks
from app.meta import errors
from app.sending import dispatch
from app.webhook.main import app
from tests.integration.test_media import JPEG, stored
from tests.support import flow
from tests.support.flow import open_handoff_reasons, sql

FB_ID = "1078683011987799"
PAGE = "fbweb:" + FB_ID
CUSTOMER = "3001"
webhook = TestClient(app)
SECRET = {"X-Fbweb-Secret": "test-fbweb-secret"}


@pytest.fixture
def sent(monkeypatch):
    monkeypatch.setattr(tasks, "publish", lambda *args: True)
    calls: list[tuple[str, int]] = []  # (kind, job run)
    runs = [0]

    def ok(kind):
        def send(*args, **kwargs):
            calls.append((kind, runs[0]))
            return errors.Outcome(errors.OK, "ok"), f"mid.${len(calls)}"

        return send

    real = dispatch.handle_send

    def counted(job):
        runs[0] += 1
        return real(job)

    monkeypatch.setitem(dispatch.HANDLERS, "send", counted)
    monkeypatch.setattr(fbweb_client, "send_text", ok("text"))
    monkeypatch.setattr(fbweb_client, "send_file", ok("file"))
    with flow.cleaned():
        flow.add_page(PAGE, "Web Shop", channel="fbweb", fbweb_mode="live")
        image = stored("a.jpg", JPEG)
        flow.make_catalog(
            {"T_FILES": {"variants": {"en": {"text": "Look", "files": [image]}},
                         "triggers": [{"phrase": "show me"}]}},
            page_id=PAGE,
        )  # fmt: skip
        yield calls


def say(text: str) -> None:
    chat = {"psid": CUSTOMER, "name": "Nimal Perera",
            "bubbles": [{"mid": "mid.$in1", "dir": "in", "text": text}]}  # fmt: skip
    assert webhook.post(f"/webhooks/fbweb/{FB_ID}/events", json=chat, headers=SECRET).json()
    flow.run_jobs("decide", "send", pages=(PAGE,))


def test_each_bubble_gets_its_own_run(sent):
    say("show me")
    assert [kind for kind, _ in sent] == ["text", "file"]
    assert sent[0][1] != sent[1][1]  # two runs of the send job
    o = flow.outbound(CUSTOMER, PAGE)
    assert (o.status, o.parts_sent) == ("sent", 2)
    assert open_handoff_reasons(CUSTOMER, PAGE) == []


def test_a_crash_while_the_next_bubble_is_typed_never_resends_it(sent, monkeypatch):
    def crash(*args, **kwargs):
        raise SystemExit  # the worker dies while the bridge types the file

    monkeypatch.setattr(fbweb_client, "send_file", crash)
    with pytest.raises(SystemExit):
        say("show me")
    sql("UPDATE jobs SET status = 'pending', claimed_until = NULL WHERE kind = 'send' "
        "AND status = 'claimed'")  # the sweeper gives the job back  # fmt: skip
    flow.run_jobs("send", pages=(PAGE,))
    assert [kind for kind, _ in sent] == ["text"]  # the file was not sent again
    assert open_handoff_reasons(CUSTOMER, PAGE) == ["SEND_UNCERTAIN"]
