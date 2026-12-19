"""Builders for Telegram Bot API updates to the customer bot's webhook (design §32.5).

Shapes follow Docs/telegram-feasibility.md. All ids are fake.
"""

import itertools
import time

TEST_BOT_TOKEN = "1234567:test-customer-bot-token"
TEST_WEBHOOK_SECRET = "test-telegram-webhook-secret"
OWNER = 700000001  # the business account
CONNECTION = "test-connection-1"
PAGE_ID = f"tg:{OWNER}"

_ids = itertools.count(1)


def headers(secret: str = TEST_WEBHOOK_SECRET) -> dict:
    return {"X-Telegram-Bot-Api-Secret-Token": secret}


def connection(*, cid=CONNECTION, owner=OWNER, enabled=True, can_reply=True, can_read=True):
    rights = {"can_reply": can_reply, "can_read_messages": can_read} if enabled else {}
    return {
        "update_id": next(_ids),
        "business_connection": {
            "id": cid,
            "user": {"id": owner, "is_bot": False, "first_name": "Shop", "last_name": "Owner",
                     "username": "shop_owner"},
            "user_chat_id": owner,
            "date": int(time.time()),
            "rights": rights,
            "is_enabled": enabled,
        },
    }  # fmt: skip


def message(customer: int, *, text: str | None = "hello", sender: int | None = None,
            first_name="Nimal", cid=CONNECTION, bot=False, chat_type="private", date=None,
            message_id=None, **content) -> dict:  # fmt: skip
    """A business message in the customer's chat. `sender` defaults to the customer; pass
    OWNER for a staff message, or `bot=True` for one the customer bot sent."""
    sender = customer if sender is None else sender
    body = {
        "business_connection_id": cid,
        "message_id": message_id or next(_ids),
        "date": date or int(time.time()),
        "chat": {"id": customer, "type": chat_type, "first_name": "x"},
        "from": {"id": sender, "is_bot": False, "first_name": first_name},
        **content,
    }
    if text is not None:
        body["text"] = text
    if bot:
        body["sender_business_bot"] = {"id": 999, "is_bot": True, "first_name": "Bot"}
    return {"update_id": next(_ids), "business_message": body}


def callback(customer: int, data: str, *, cid=CONNECTION, first_name="Nimal") -> dict:
    return {
        "update_id": next(_ids),
        "callback_query": {
            "id": f"cb{next(_ids)}",
            "from": {"id": customer, "is_bot": False, "first_name": first_name},
            "chat_instance": "1",
            "data": data,
            "message": {
                "business_connection_id": cid,
                "message_id": next(_ids),
                "date": int(time.time()),
                "chat": {"id": customer, "type": "private"},
                "sender_business_bot": {"id": 999, "is_bot": True, "first_name": "Bot"},
            },
        },
    }
