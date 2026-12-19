"""Approving, ignoring, and losing Telegram connections (design §32.8, plan S28.4)."""

import pytest
from fastapi.testclient import TestClient

from app.budget.blockers import CannotResolve, resolve_blocker
from app.db.session import transaction
from app.jobs import tasks
from app.pages import PageError, remove_page
from app.telegram import connections
from app.webhook.main import TELEGRAM_PATH, app
from tests.support import flow
from tests.support import telegram as tg
from tests.support.flow import sql

client = TestClient(app)
CUSTOMER = 500000002


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(tasks, "publish", lambda *args: True)
    with flow.cleaned():
        connections.forget_approved()
        yield flow.flow_user()
    connections.forget_approved()


def post(update):
    return client.post(TELEGRAM_PATH, json=update, headers=tg.headers())


def approve(user, cid=tg.CONNECTION) -> str:
    with transaction() as session:
        return connections.approve(session, cid, user)


def blockers(page_id=tg.PAGE_ID):
    return sql(
        "SELECT kind FROM automation_blockers WHERE page_id = :p AND resolved_at IS NULL "
        "ORDER BY kind", p=page_id,
    ).scalars().all()  # fmt: skip


def connection(cid=tg.CONNECTION):
    return sql("SELECT * FROM telegram_connections WHERE id = :c", c=cid).one()


def test_approve_makes_a_quiet_telegram_page_that_hears_its_customers(clean):
    post(tg.connection())
    assert approve(clean) == tg.PAGE_ID
    page = sql("SELECT * FROM pages WHERE id = :p", p=tg.PAGE_ID).one()
    assert (page.channel, page.name, page.status, page.token_encrypted) == (
        "telegram", "Shop Owner", "active", None)  # fmt: skip
    assert page.languages == ["si", "si-Latn", "en"]
    assert blockers() == ["NO_CAP"]  # quiet until an admin sets a cap
    assert (connection().status, connection().page_id) == ("approved", tg.PAGE_ID)
    actions = sql("SELECT action FROM audit_log WHERE target_id = :p ORDER BY id",
                  p=tg.PAGE_ID).scalars().all()  # fmt: skip
    assert actions[-2:] == ["page_add", "tg_approve"]

    post(tg.message(CUSTOMER, text="hi"))
    assert sql("SELECT count(*) FROM conversations WHERE page_id = :p", p=tg.PAGE_ID).scalar() == 1


@pytest.mark.parametrize("update", [tg.connection(enabled=False), tg.connection(can_reply=False)])
def test_approve_needs_the_right_to_reply(clean, update):
    post(update)
    with pytest.raises(PageError, match="right to reply"):
        approve(clean)


def test_approve_and_ignore_only_a_waiting_connection(clean):
    with pytest.raises(PageError, match="not waiting"):
        approve(clean, "unknown")
    post(tg.connection())
    approve(clean)
    with pytest.raises(PageError, match="not waiting"):
        approve(clean)
    with pytest.raises(PageError, match="not waiting"), transaction() as session:
        connections.ignore(session, tg.CONNECTION, clean)


def test_ignored_connection_stays_unheard(clean):
    post(tg.connection())
    with transaction() as session:
        connections.ignore(session, tg.CONNECTION, clean)
    post(tg.connection())  # Telegram reports it again: still ignored
    assert connection().status == "ignored"
    post(tg.message(CUSTOMER))
    assert sql("SELECT count(*) FROM conversations WHERE page_id = :p", p=tg.PAGE_ID).scalar() == 0


def test_disconnect_pauses_the_page_until_reconnected_and_resolved(clean):
    post(tg.connection())
    approve(clean)
    post(tg.connection(enabled=False))
    assert "TG_DISCONNECTED" in blockers()
    with (
        transaction() as session,
        pytest.raises(CannotResolve, match="turned the bot back on.*approve it again on Pages"),
    ):
        resolve_blocker(session, "TG_DISCONNECTED", clean, tg.PAGE_ID)
    post(tg.connection())  # turned back on: the pause stays until an admin resolves it
    assert "TG_DISCONNECTED" in blockers()
    with transaction() as session:
        assert resolve_blocker(session, "TG_DISCONNECTED", clean, tg.PAGE_ID)
    assert "TG_DISCONNECTED" not in blockers()


def test_losing_the_right_to_reply_pauses_too(clean):
    post(tg.connection())
    approve(clean)
    post(tg.connection(can_reply=False))
    assert "TG_DISCONNECTED" in blockers()


def test_a_new_connection_of_the_same_account_replaces_the_old_one(clean):
    post(tg.connection())
    approve(clean)
    post(tg.connection(cid="second"))
    assert approve(clean, "second") == tg.PAGE_ID
    assert (connection().status, connection().page_id) == ("ignored", None)
    assert connection("second").status == "approved"
    assert blockers() == ["NO_CAP"]  # the Page was reused, not made again


def test_removing_the_page_ignores_its_connection_and_approving_brings_it_back(clean):
    post(tg.connection())
    approve(clean)
    with transaction() as session:
        remove_page(session, tg.PAGE_ID, clean)
    assert connection().status == "ignored"
    connections.forget_approved()
    post(tg.message(CUSTOMER))
    assert sql("SELECT count(*) FROM conversations WHERE page_id = :p", p=tg.PAGE_ID).scalar() == 0
    approve(clean)
    assert sql("SELECT status FROM pages WHERE id = :p", p=tg.PAGE_ID).scalar() == "active"
