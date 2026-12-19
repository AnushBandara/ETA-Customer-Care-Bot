"""The dashboard for Telegram accounts (design §32.9, plan S28.7)."""

import pytest
from fastapi.testclient import TestClient

from app.db.session import transaction
from app.messages import media, versions
from app.telegram import connections
from app.webhook.main import TELEGRAM_PATH
from app.webhook.main import app as webhook_app
from tests.integration.test_screens import post, screens, signed_in  # noqa: F401 (fixture)
from tests.support import flow
from tests.support import telegram as tg
from tests.support.flow import sql

PAGE = tg.PAGE_ID
CUSTOMER = 500000001


@pytest.fixture(autouse=True)
def reload():
    connections.forget_approved()
    yield
    connections.forget_approved()


def waiting(rights='{"can_reply": true, "can_read_messages": true}', enabled=True) -> None:
    sql(
        "INSERT INTO telegram_connections (id, user_id, account_name, username, rights, "
        "is_enabled) VALUES (:c, :u, 'Shop Owner', 'shopowner', CAST(:r AS jsonb), :e)",
        c=tg.CONNECTION, u=tg.OWNER, r=rights, e=enabled,
    )  # fmt: skip


def approved() -> TestClient:
    waiting()
    c = signed_in()
    assert post(c, f"/telegram/connections/{tg.CONNECTION}/approve").status_code == 200
    return c


def test_waiting_accounts_are_listed_and_only_admins_get_buttons():
    waiting()
    admin = signed_in().get("/pages").text
    assert "Telegram accounts waiting" in admin and "Shop Owner" in admin and "@shopowner" in admin
    assert f"/telegram/connections/{tg.CONNECTION}/approve" in admin
    rep = signed_in("rep")
    assert "Shop Owner" in rep.get("/pages").text
    assert "/approve" not in rep.get("/pages").text
    assert post(rep, f"/telegram/connections/{tg.CONNECTION}/approve").status_code == 403


def test_approve_shows_the_telegram_page_without_meta_parts():
    c = approved()
    view = c.get(f"/pages/{PAGE}").text
    assert "Telegram account" in view and "Telegram Business" in view
    for meta_only in ("Replace the token", "Ice breakers", "Set up labels and menu",
                      "Start message"):  # fmt: skip
        assert meta_only not in view
    assert sql("SELECT status FROM telegram_connections").scalar() == "approved"
    listing = c.get("/pages").text
    assert "Telegram" in listing and "Not used" in listing  # no labels on Telegram


def test_the_page_form_saves_on_a_telegram_page():
    c = approved()
    response = post(c, f"/pages/{PAGE}", name="Shop TG", languages=["en"], default_language="en",
                    human_label="Talk to a person", start_message_key="")  # fmt: skip
    assert response.status_code == 200, response.text
    assert sql("SELECT name FROM pages WHERE id = :p", p=PAGE).scalar() == "Shop TG"


def test_a_missing_right_to_mark_read_is_shown():
    waiting('{"can_reply": true}')
    c = signed_in()
    post(c, f"/telegram/connections/{tg.CONNECTION}/approve")
    assert "Chats the bot answered stay unread too" in c.get(f"/pages/{PAGE}").text


def test_an_account_that_may_not_reply_cannot_be_approved():
    waiting('{"can_read_messages": true}')
    response = post(signed_in(), f"/telegram/connections/{tg.CONNECTION}/approve")
    assert response.status_code == 400 and "right to reply" in response.text
    assert sql("SELECT count(*) FROM pages WHERE id = :p", p=PAGE).scalar() == 0


def test_a_turned_off_connection_is_not_listed():
    waiting(enabled=False)
    assert "Shop Owner" not in signed_in().get("/pages").text


def test_ignore():
    waiting()
    c = signed_in()
    assert post(c, f"/telegram/connections/{tg.CONNECTION}/ignore").status_code == 200
    assert sql("SELECT status FROM telegram_connections").scalar() == "ignored"
    page = c.get("/pages").text
    assert "Ignored" in page and "/ignore" not in page  # it can still be approved later
    assert post(c, f"/telegram/connections/{tg.CONNECTION}/ignore").status_code == 400


def test_meta_setup_is_refused_and_removal_needs_no_meta():
    c = approved()
    assert post(c, f"/pages/{PAGE}/setup").status_code == 404
    assert "remove the bot in the Telegram app" in c.get(f"/pages/{PAGE}").text
    assert post(c, f"/pages/{PAGE}/remove", confirm=PAGE).status_code == 303
    assert sql("SELECT status FROM pages WHERE id = :p", p=PAGE).scalar() == "removed"
    assert sql("SELECT status FROM telegram_connections").scalar() == "ignored"


def telegram_handoff() -> int:
    hook = TestClient(webhook_app)
    body = tg.message(CUSTOMER, text="hello")
    assert hook.post(TELEGRAM_PATH, json=body, headers=tg.headers()).status_code == 200
    flow.run_jobs("decide", pages=(PAGE,))  # cap 0: the account is quiet, staff answer
    return sql("SELECT id FROM conversations WHERE page_id = :p", p=PAGE).scalar()


def test_conversation_and_queue_point_staff_to_the_telegram_app():
    c = approved()
    conv_id = telegram_handoff()
    view = c.get(f"/conversations/{conv_id}").text
    assert "Open this chat in the Telegram app" in view
    assert "Refresh name from Meta" not in view and "<dt>Labels</dt>" not in view
    assert post(c, f"/conversations/{conv_id}/refresh-name").status_code == 400
    assert '<span class="tag">Telegram</span>' in c.get("/queue?owner=all").text


def test_pictures_over_10_mb_are_refused_on_a_telegram_page():
    approved()
    user = flow.flow_user()
    big = b"\xff\xd8\xff\xe0" + b"j" * (10 * 1024 * 1024 + 1)
    with transaction() as session:
        file_id = media.store(session, "big.jpg", big, user).id
        message = versions.create_message(session, PAGE, "T_BIG", "T_BIG", user)
    data = {"description": "", "model_available": False, "buttons": [], "triggers": [],
            "variants": {"en": {"files": [file_id]}}}  # fmt: skip
    with pytest.raises(versions.InvalidMessage) as refused, transaction() as session:
        versions.save_version(session, message.id, data, user)
    assert "big.jpg is a picture over 10 MB" in str(refused.value)
    with transaction() as session:  # the same file is fine on a Facebook Page
        on_meta = versions.create_message(session, flow.PAGE, "T_BIG", "T_BIG", user)
        versions.save_version(session, on_meta.id, data, user)
