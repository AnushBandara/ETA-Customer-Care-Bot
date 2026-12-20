"""Telegram updates to events (design §32.5)."""

import pytest

from app.telegram.parse import Approved, is_telegram_page, parse_update, to_event
from tests.support import telegram as tg

CUSTOMER = 500000001
APPROVED = {tg.CONNECTION: Approved(tg.PAGE_ID, tg.OWNER)}


def event(update):
    return to_event(parse_update(update), APPROVED)


def test_customer_text():
    ev = event(tg.message(CUSTOMER, text="hi", message_id=7, date=1_700_000_000))
    assert (ev.page_id, ev.psid, ev.source_key, ev.mid) == (tg.PAGE_ID, str(CUSTOMER),
                                                           f"tg:{CUSTOMER}:7", "7")  # fmt: skip
    assert (ev.kind, ev.direction, ev.actionable, ev.text) == ("text", "in", True, "hi")
    assert ev.first_name == "Nimal"
    assert ev.meta_ts.timestamp() == 1_700_000_000


@pytest.mark.parametrize(
    ("content", "types"),
    [
        ({"photo": [{"file_id": "f"}], "caption": "see"}, ["photo"]),
        ({"voice": {"file_id": "f"}}, ["voice"]),
        ({"sticker": {"file_id": "f"}}, ["sticker"]),
        ({"something_new": {}}, ["something_new"]),  # content Telegram adds later
    ],
)
def test_customer_media_is_an_attachment(content, types):
    ev = event(tg.message(CUSTOMER, text=None, **content))
    assert (ev.kind, ev.attachment_types, ev.actionable) == ("attachment", types, True)


def test_text_with_media_is_an_attachment():
    ev = event(tg.message(CUSTOMER, text="hi", photo=[{"file_id": "f"}]))
    assert ev.kind == "attachment"


def test_staff_and_bot_messages_are_not_answered():
    staff = event(tg.message(CUSTOMER, sender=tg.OWNER))
    assert (staff.kind, staff.direction, staff.actionable) == ("echo_staff", "out", False)
    assert staff.first_name is None  # the owner's name never becomes the customer's
    bot = event(tg.message(CUSTOMER, bot=True, sender=tg.OWNER))
    assert (bot.kind, bot.actionable) == ("echo_bot", False)


@pytest.mark.parametrize(
    "update",
    [
        tg.message(CUSTOMER, cid="unknown"),  # not approved
        tg.message(CUSTOMER, chat_type="group"),
        tg.message(CUSTOMER, sender=123),  # someone else in the chat
        tg.message(CUSTOMER, text=None, pinned_message={}),  # service message
        tg.callback(CUSTOMER, "BTN:x", cid="unknown"),
        tg.connection(),
        {"update_id": 1, "edited_business_message": {}},
    ],
)
def test_ignored(update):
    assert event(update) is None


def test_button_tap_is_a_quick_reply():
    update = tg.callback(CUSTOMER, "BTN:deposit")
    ev = event(update)
    assert (ev.kind, ev.payload, ev.psid, ev.actionable) == ("quick_reply", "BTN:deposit",
                                                             str(CUSTOMER), True)  # fmt: skip
    assert ev.source_key == f"tg:cb:{update['callback_query']['id']}"


def test_tap_without_data_or_from_another_chat_is_ignored():
    update = tg.callback(CUSTOMER, "BTN:x")
    update["callback_query"]["message"]["chat"]["id"] = 42
    assert event(update) is None
    update = tg.callback(CUSTOMER, "")
    assert event(update) is None


def test_connection_update():
    update = parse_update(tg.connection())
    conn = update.business_connection
    assert (conn.id, conn.user.id, conn.is_enabled) == (tg.CONNECTION, tg.OWNER, True)
    assert conn.account_name == "Shop Owner"
    assert conn.rights == {"can_reply": True, "can_read_messages": True}
    assert update.connection_id is None


def test_account_name_falls_back_to_the_id():
    body = tg.connection()
    body["business_connection"]["user"] = {"id": 5}
    assert parse_update(body).business_connection.account_name == "5"


def test_not_an_update():
    with pytest.raises(ValueError, match="not a Telegram update"):
        parse_update({"object": "page"})


def test_telegram_page_ids():
    assert is_telegram_page("tg:1")
    assert not is_telegram_page("100000000000001")
