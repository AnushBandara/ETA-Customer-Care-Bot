"""T23 Telegram Business against the running stack (requirements §11, design §32.12).

Updates go to the webhook container with the secret header; the workers answer through the
fake Telegram. The detailed cases are in tests/integration/test_telegram_*.py; here each part
of T23 runs once end to end. The 10 MB picture rule is checked in test_telegram_dashboard.py,
and the alert for a paused account in the alert tests (any open blocker alerts).
"""

import subprocess
import time

import httpx
import pytest

from app.db.session import transaction
from app.messages import media
from app.telegram import connections
from tests.acceptance.conftest import TELEGRAM, settle, texts, wait
from tests.acceptance.conftest import post as meta_post
from tests.integration.test_media import JPEG, MP3
from tests.support import flow
from tests.support import telegram as tg
from tests.support import webhook as wh
from tests.support.flow import sql

PAGE = tg.PAGE_ID
APPROVED_RELOAD = 5.5  # the webhook reloads its approved list at most every 5 s (§26.3)


def send(update: dict, secret: str = tg.TEST_WEBHOOK_SECRET) -> httpx.Response:
    return httpx.post("http://127.0.0.1:55001/webhooks/telegram", json=update,
                      headers=tg.headers(secret), timeout=10)  # fmt: skip


def say(customer: int, **message) -> None:
    assert send(tg.message(customer, **message)).status_code == 200
    settle()


def replies(customer: int) -> list[dict]:
    return [c for c in TELEGRAM.calls("/send") if str(c["body"].get("chat_id")) == str(customer)]


def reads(customer: int) -> list[dict]:
    calls = TELEGRAM.calls("/readBusinessMessage")
    return [c["body"] for c in calls if str(c["body"]["chat_id"]) == str(customer)]


def handoffs(customer: int) -> list[str]:
    return flow.open_handoff_reasons(str(customer), PAGE)


def open_blockers() -> list[tuple[str, str | None]]:
    rows = sql("SELECT kind, page_id FROM automation_blockers WHERE resolved_at IS NULL").all()
    return [(r.kind, r.page_id) for r in rows]


@pytest.fixture
def catalog():
    """The account connects the bot; an admin approves it, sets a cap, and adds messages."""
    assert send(tg.connection()).status_code == 200
    user = flow.flow_user()
    with transaction() as session:
        connections.approve(session, tg.CONNECTION, user)
        jpg = media.store(session, "a.jpg", JPEG, user).id
        mp3 = media.store(session, "b.mp3", MP3, user).id
    sql("UPDATE budget_periods SET cap_micro = :c WHERE page_id = :p", c=flow.FLOW_CAP, p=PAGE)
    sql("UPDATE automation_blockers SET resolved_at = now() WHERE page_id = :p "
        "AND resolved_at IS NULL", p=PAGE)  # fmt: skip
    button = {"button_id": "T_MORE", "labels": {"en": "More"}, "target_key": "T_PLAIN"}
    flow.make_catalog(
        {
            "T_HELLO": {"variants": {"en": {"text": "Hi {first_name}", "text_no_name": "Hi"}},
                        "triggers": [{"phrase": "hello there"}], "buttons": [button]},
            "T_PLAIN": {"variants": {"en": {"text": "Here it is"}},
                        "triggers": [{"phrase": "plain please"}]},
            "T_FILES": {"variants": {"en": {"text": "Watch", "files": [jpg, mp3]}},
                        "triggers": [{"phrase": "show me"}]},
        },
        page_id=PAGE,
    )  # fmt: skip
    time.sleep(APPROVED_RELOAD)


def test_t23_a_connection_waits_for_approval_and_starts_paused():
    assert send(tg.connection()).status_code == 200
    row = sql("SELECT status, page_id FROM telegram_connections").one()
    assert (row.status, row.page_id) == ("waiting", None)
    say(510001, text="hello there")
    assert sql("SELECT count(*) FROM conversations WHERE page_id = :p", p=PAGE).scalar() == 0
    with transaction() as session:
        connections.approve(session, tg.CONNECTION, flow.flow_user())
    assert open_blockers() == [("NO_CAP", PAGE)]  # quiet until an admin sets a cap


def test_t23_a_wrong_secret_saves_nothing(catalog):
    assert send(tg.message(510002, text="hello there"), secret="wrong").status_code == 401
    settle()
    assert sql("SELECT count(*) FROM conversations WHERE page_id = :p", p=PAGE).scalar() == 0
    assert replies(510002) == []


def test_t23_a_text_is_answered_as_the_account_with_the_name_then_read(catalog):
    say(510003, text="hello there", first_name="Kasun", message_id=9001)
    (reply,) = replies(510003)
    assert reply["body"]["business_connection_id"] == tg.CONNECTION
    assert reply["body"]["text"] == "Hi Kasun"
    assert reply["body"]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "BTN:T_MORE"
    wait(lambda: reads(510003), what="the chat to be marked read")
    assert reads(510003)[0]["message_id"] == 9001


def test_t23_a_button_tap_sends_its_message(catalog):
    say(510004, text="hello there")
    assert send(tg.callback(510004, "BTN:T_MORE")).status_code == 200
    settle()
    assert [r["body"]["text"] for r in replies(510004)] == ["Hi Nimal", "Here it is"]


@pytest.mark.parametrize(
    ("customer", "content"),
    [
        (510011, {"text": None, "photo": [{"file_id": "p", "file_unique_id": "u", "width": 1,
                                           "height": 1}]}),
        (510012, {"text": None, "voice": {"file_id": "v", "file_unique_id": "u", "duration": 2}}),
        (510013, {"text": None, "sticker": {"file_id": "s", "file_unique_id": "u",
                                            "type": "regular", "width": 1, "height": 1}}),
        (510014, {"text": "can I talk to a person"}),
    ],
    ids=["image", "voice", "sticker", "person"],
)  # fmt: skip
def test_t23_media_or_a_person_request_hands_off_silently_and_stays_unread(
    catalog, customer, content
):
    say(customer, **content)
    assert handoffs(customer) and replies(customer) == []
    time.sleep(1)
    assert reads(customer) == []


def test_t23_staff_take_over_and_the_bots_own_message_never_does(catalog):
    say(510020, text="hello there")
    say(510020, text="Thanks!", bot=True)  # a message the bot sent, seen again
    assert flow.conv("510020", PAGE).ownership == "bot"
    say(510020, text="I will help you", sender=tg.OWNER)  # staff typed in Telegram
    assert flow.conv("510020", PAGE).ownership == "human"
    assert "STAFF_TAKEOVER" in handoffs(510020)


def test_t23_a_second_reply_reuses_the_uploaded_files(catalog):
    say(510030, text="show me")
    say(510031, text="show me")
    first, second = replies(510030), replies(510031)
    methods = [c["path"].rsplit("/", 1)[1] for c in second]
    assert methods == ["sendMessage", "sendPhoto", "sendVoice"]
    assert isinstance(first[1]["body"]["photo"], dict)  # uploaded
    assert isinstance(second[1]["body"]["photo"], str)  # by file_id


def test_t23_disconnecting_pauses_only_that_account(catalog):
    assert send(tg.connection(enabled=False)).status_code == 200
    assert open_blockers() == [("TG_DISCONNECTED", PAGE)]
    say(510040, text="hello there")
    assert replies(510040) == []  # the account is paused
    assert meta_post(wh.text("acc-t23-fb", "plain please")).status_code == 200
    settle()
    assert texts("acc-t23-fb") == ["Here it is"]  # the Facebook Page still answers


def test_t23_the_bot_token_never_appears_in_logs(catalog):
    say(510050, text="hello there")
    logs = subprocess.run(  # noqa: S603
        ["docker", "compose", "-f", "docker-compose.test.yml", "--profile", "stack", "logs",  # noqa: S607
         "--no-color", "webhook", "worker-fast", "worker-bg", "beat", "dashboard"],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    assert logs
    for secret in (tg.TEST_BOT_TOKEN, "test-customer-bot-token", tg.TEST_WEBHOOK_SECRET):
        assert secret not in logs, secret
