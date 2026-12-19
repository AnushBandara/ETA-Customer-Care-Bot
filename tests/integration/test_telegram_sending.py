"""Replies on a Telegram Page through the fake Telegram (design §32.6, plan S28.5).

Each test drives the real flow: the Telegram webhook, the decide job, the send job.
"""

import httpx
import pytest
from fastapi.testclient import TestClient

from app.jobs import tasks
from app.sending import dispatch
from app.telegram import client as tg_client
from app.telegram import connections
from app.webhook.main import TELEGRAM_PATH, app
from tests.integration.test_media import JPEG, MP3, MP4, stored
from tests.support import flow
from tests.support import telegram as tg
from tests.support.flow import open_handoff_reasons, sql

GIF = b"GIF89a" + b"g" * 40
webhook = TestClient(app)
CUSTOMER = 500000001
PAGE = tg.PAGE_ID


@pytest.fixture(autouse=True)
def fake(fake_telegram, monkeypatch):
    monkeypatch.setattr(tasks, "publish", lambda *args: True)
    http = httpx.Client(base_url=f"{fake_telegram.url}/bot{tg.TEST_BOT_TOKEN}")
    monkeypatch.setattr(tg_client, "_http", lambda: http)
    with flow.cleaned():
        flow.add_page(PAGE, "Shop", channel="telegram")
        connect()
        yield fake_telegram
        connections.forget_approved()
    http.close()


def connect() -> None:
    sql(
        "INSERT INTO telegram_connections (id, user_id, account_name, rights, is_enabled, status, "
        "page_id) VALUES (:c, :u, 'Shop Owner', CAST(:r AS jsonb), true, 'approved', :p)",
        c=tg.CONNECTION, u=tg.OWNER, r='{"can_reply": true, "can_read_messages": true}', p=PAGE,
    )  # fmt: skip
    connections.forget_approved()


def catalog(variant: dict, files_first: bool = False, buttons: bool = True) -> None:
    button = {"button_id": "T_NEXT", "labels": {"en": "Next"}, "target_key": "T_PLAIN"}
    flow.make_catalog(
        {
            "T_FILES": {
                "variants": {"en": variant},
                "triggers": [{"phrase": "show me"}],
                "files_first": files_first,
                "buttons": [button] if buttons else [],
            },
            "T_PLAIN": {"variants": {"en": {"text": "Plain"}}},
        },
        page_id=PAGE,
    )


def post(text: str = "show me", customer: int = CUSTOMER) -> None:
    body = tg.message(customer, text=text)
    assert webhook.post(TELEGRAM_PATH, json=body, headers=tg.headers()).status_code == 200


def say(text: str = "show me", customer: int = CUSTOMER) -> None:
    post(text, customer)
    flow.run_jobs("decide", "send", pages=(PAGE,))


def outbound(customer: int = CUSTOMER):
    return flow.outbound(str(customer), PAGE)


def handoffs(customer: int = CUSTOMER) -> list[str]:
    return open_handoff_reasons(str(customer), PAGE)


def sends(fake) -> list[dict]:
    return fake.calls("/send")


def method(call: dict) -> str:
    return call["path"].rsplit("/", 1)[1]


def blockers() -> list[str]:
    return list(
        sql(
            "SELECT kind FROM automation_blockers WHERE page_id = :p AND resolved_at IS NULL",
            p=PAGE,
        ).scalars()
    )


# --- success ---------------------------------------------------------------------------------


def test_a_text_reply_goes_out_as_the_account_with_buttons(fake):
    catalog({"text": "Hello there"})
    say()
    (call,) = sends(fake)
    body = call["body"]
    assert method(call) == "sendMessage"
    assert body["business_connection_id"] == tg.CONNECTION
    assert str(body["chat_id"]) == str(CUSTOMER)
    assert body["text"] == "Hello there"
    assert "parse_mode" not in body  # plain text: nothing is read as formatting
    assert body["reply_markup"] == {
        "inline_keyboard": [[{"text": "Next", "callback_data": "BTN:T_NEXT"}]]
    }
    o = outbound()
    assert o.status == "sent"
    assert o.meta_mid.isdigit()  # Telegram's message id
    assert handoffs() == []


def test_the_name_comes_with_the_message_and_is_never_looked_up(fake):
    catalog({"text": "Hi {first_name}", "text_no_name": "Hi"}, buttons=False)
    say()
    assert sends(fake)[0]["body"]["text"] == "Hi Nimal"
    assert sql("SELECT count(*) FROM jobs WHERE kind = 'profile'").scalar() == 0


def test_files_upload_once_then_go_by_file_id(fake):
    jpg, mp3, gif = stored("a.jpg", JPEG), stored("c.mp3", MP3), stored("d.gif", GIF)
    catalog({"text": "Watch", "files": [jpg, mp3, gif]})
    say()
    first = sends(fake)
    assert [method(c) for c in first] == [
        "sendMessage", "sendPhoto", "sendVoice", "sendAnimation"
    ]  # fmt: skip
    assert first[1]["body"]["photo"] == {"filename": f"file{jpg}", "size": len(JPEG)}
    assert first[1]["body"]["business_connection_id"] == tg.CONNECTION
    assert ["reply_markup" in c["body"] for c in first] == [False, False, False, True]
    o = outbound()
    assert (o.status, o.parts_sent) == ("sent", 4)
    saved = dict(
        sql("SELECT media_id, attachment_id FROM page_media WHERE page_id = :p", p=PAGE).all()
    )
    assert set(saved) == {jpg, mp3, gif}
    say(customer=CUSTOMER + 1)
    again = sends(fake)[4:]
    assert again[1]["body"]["photo"] == saved[jpg]  # by file_id, no upload
    assert again[2]["body"]["voice"] == saved[mp3]


def test_a_video_goes_as_a_video(fake):
    catalog({"files": [stored("b.mp4", MP4)]}, buttons=False)
    say()
    assert [method(c) for c in sends(fake)] == ["sendVideo"]


def test_enabling_a_message_with_files_queues_no_upload(fake):
    catalog({"text": "Watch", "files": [stored("a.jpg", JPEG)]})
    assert sql("SELECT count(*) FROM jobs WHERE kind = 'media_upload'").scalar() == 0


def test_a_refused_file_id_is_uploaded_again_once(fake):
    jpg = stored("a.jpg", JPEG)
    sql(
        "INSERT INTO page_media (page_id, media_id, attachment_id, uploaded_at) "
        "VALUES (:p, :m, 'gone', now())",
        p=PAGE, m=jpg,
    )  # fmt: skip
    catalog({"files": [jpg]}, buttons=False)
    refused = "Bad Request: wrong file identifier/HTTP URL specified"
    fake.script({"path": "sendPhoto", "status": 400, "description": refused})
    say()
    first, second = sends(fake)
    assert first["body"]["photo"] == "gone"
    assert second["body"]["photo"]["size"] == len(JPEG)
    assert outbound().status == "sent"


def test_a_later_bubble_waits_once_for_a_short_throttle(fake, monkeypatch):
    waits = []
    monkeypatch.setattr(dispatch.time, "sleep", waits.append)
    catalog({"text": "Watch", "files": [stored("a.jpg", JPEG)]}, buttons=False)
    fake.script({"path": "sendPhoto", "status": 429, "retry_after": 2})
    say()
    assert waits == [2]
    assert [method(c) for c in sends(fake)] == ["sendMessage", "sendPhoto", "sendPhoto"]
    assert (outbound().status, outbound().parts_sent) == ("sent", 2)


def test_a_later_bubble_does_not_wait_for_a_long_throttle(fake, monkeypatch):
    waits = []
    monkeypatch.setattr(dispatch.time, "sleep", waits.append)
    catalog({"text": "Watch", "files": [stored("a.jpg", JPEG)]}, buttons=False)
    fake.script({"path": "sendPhoto", "status": 429, "retry_after": 30})
    say()
    assert waits == []
    assert handoffs() == ["SEND_FAILED"]


# --- failures --------------------------------------------------------------------------------


def test_a_throttle_waits_at_least_as_long_as_telegram_says(fake):
    catalog({"text": "Hello"}, buttons=False)
    fake.script({"path": "sendMessage", "status": 429, "retry_after": 40})
    post()
    flow.run_jobs("decide", pages=(PAGE,))
    flow.run_jobs("send", pages=(PAGE,), now=False)  # the retry is not due yet
    assert outbound().status == "queued"
    wait = sql(
        "SELECT extract(epoch FROM j.due_at - now()) FROM jobs j JOIN conversations c "
        "ON c.id = j.conversation_id WHERE c.page_id = :p AND j.kind = 'send' "
        "AND j.status = 'pending'",
        p=PAGE,
    ).scalar()
    assert wait > 35


@pytest.mark.parametrize(
    ("status", "description", "blocker"),
    [
        (401, "Unauthorized", "TG_AUTH"),
        (403, "Forbidden: not enough rights", "TG_DISCONNECTED"),
        (400, "Bad Request: BUSINESS_CONNECTION_INVALID", "TG_DISCONNECTED"),
    ],
)
def test_a_bad_token_or_lost_connection_pauses_the_page(fake, status, description, blocker):
    catalog({"text": "Hello"}, buttons=False)
    fake.script({"path": "sendMessage", "status": status, "description": description})
    say()
    assert outbound().status == "failed"
    assert blockers() == [blocker]
    assert handoffs() == ["SEND_FAILED"]
    detail = sql(
        "SELECT details FROM automation_blockers WHERE page_id = :p AND resolved_at IS NULL",
        p=PAGE,
    ).scalar()
    assert description not in detail  # Telegram's text is never stored


def test_another_bad_request_goes_to_staff_without_a_pause(fake):
    catalog({"text": "Hello"}, buttons=False)
    fake.script(
        {"path": "sendMessage", "status": 400, "description": "Bad Request: chat not found"}
    )
    say()
    assert (outbound().status, outbound().error_code) == ("failed", "http_400")
    assert blockers() == []
    assert handoffs() == ["SEND_FAILED"]


def test_a_server_error_is_uncertain_and_never_resent(fake):
    catalog({"text": "Hello"}, buttons=False)
    fake.script({"path": "sendMessage", "status": 502})
    say()
    assert outbound().status == "uncertain"
    assert len(sends(fake)) == 1


def test_no_connection_that_is_on_pauses_the_page(fake):
    catalog({"text": "Hello"}, buttons=False)
    post()
    flow.run_jobs("decide", pages=(PAGE,))
    sql("UPDATE telegram_connections SET is_enabled = false")
    flow.run_jobs("send", pages=(PAGE,))
    assert sends(fake) == []
    assert (outbound().status, outbound().error_code) == ("failed", "no_connection")
    assert blockers() == ["TG_DISCONNECTED"]
