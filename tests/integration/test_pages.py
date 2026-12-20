"""Several Pages and added languages, end to end on the test stack (design §26, T18, T19).

Each Page's token is stored encrypted and points at the fake Meta, so every reply and label
call shows which Page's token it used.
"""

import pytest

from app import pages
from app.budget import blockers
from app.config import get_settings
from app.db.models.budget import ModelAttempt
from app.db.session import transaction
from app.jobs import tasks
from app.meta import graph as meta_graph
from app.meta.tokens import decrypt, encrypt
from tests.support import flow
from tests.support import webhook as wh
from tests.support.flow import PAGE, conv, decisions, open_handoff_reasons, outbound, post, sql

P2 = "200000000000009"
BOTH = (PAGE, P2)


@pytest.fixture(autouse=True)
def two_pages(monkeypatch, fake_meta):
    monkeypatch.setattr(tasks, "publish", lambda *args: True)
    monkeypatch.setattr(get_settings(), "graph_base_url", fake_meta.url)
    with flow.cleaned():
        sql("UPDATE pages SET token_encrypted = :t WHERE id = :p", t=encrypt("tok-one"), p=PAGE)
        flow.add_page(P2, "Shop IN", token_encrypted=encrypt("tok-two"))
        pages.forget_connected()
        meta_graph.forget_clients()
        yield fake_meta
    pages.forget_connected()
    meta_graph.forget_clients()


def hello(page_id: str, text: str, key: str = "T_HELLO", **extra) -> dict:
    return {key: {"variants": {"en": {"text": text}}, "triggers": [{"phrase": "hello there"}],
                  **extra}}  # fmt: skip


def sent(meta) -> list[tuple[str, str]]:
    """(token, text) of every reply Meta got."""
    return [
        (call["headers"]["authorization"].removeprefix("Bearer "), call["body"]["message"]["text"])
        for call in meta.calls("/me/messages")
    ]


def test_first_page_came_from_the_environment():
    # Migration 0007 made the test Page from META_PAGE_ID and META_PAGE_ACCESS_TOKEN (§26.8).
    row = sql("SELECT * FROM pages WHERE id = :p", p=PAGE).one()
    assert row.status == "active" and row.languages == ["si", "si-Latn", "en"]
    assert row.model_languages == ["si", "si-Latn", "en"]  # it worked before: unchanged


def test_each_page_answers_with_its_own_message_and_token(two_pages):
    """T18: the same key and phrase on two Pages, each with its own wording and token."""
    flow.make_catalog(hello(PAGE, "Hi from LK"))
    flow.make_catalog(hello(P2, "Hi from IN"), page_id=P2)
    post(wh.text("u1", "hello there"))
    post(wh.text("u1", "hello there", page_id=P2))  # the same person on another Page
    flow.run_jobs("decide", "send", pages=BOTH)
    assert sorted(sent(two_pages)) == [("tok-one", "Hi from LK"), ("tok-two", "Hi from IN")]
    assert conv("u1").id != conv("u1", P2).id  # two conversations (PAGE-02)


def test_another_pages_triggers_and_buttons_never_match():
    button = {"button_id": "T_TWO_BTN", "labels": {"en": "Two"}, "target_key": "T_TWO"}
    flow.make_catalog({"T_TWO": {"variants": {"en": {"text": "Two"}},
                                 "triggers": [{"phrase": "only two"}],
                                 "buttons": [button]}}, page_id=P2)  # fmt: skip
    post(wh.text("u1", "only two"))
    post(wh.quick_reply("u2", "BTN:T_TWO_BTN"))
    flow.run_jobs("decide")
    assert decisions("u1")[-1].handoff_reason == "NO_MATCH"
    assert decisions("u2")[-1].handoff_reason == "NO_MATCH"
    post(wh.quick_reply("u3", "BTN:T_TWO_BTN", "Show me the second one", page_id=P2))
    flow.run_jobs("decide", pages=(P2,))
    assert decisions("u3", P2)[-1].message_key == "T_TWO"  # its own Page's button works


def test_unknown_and_removed_pages_save_nothing():
    post(wh.text("u1", "hello there", page_id="999999"))
    assert sql("SELECT count(*) FROM conversations WHERE page_id = '999999'").scalar() == 0
    with transaction() as session:
        pages.remove_page(session, P2, flow.flow_user())
    post(wh.text("u1", "hello there", page_id=P2))
    assert sql("SELECT count(*) FROM conversations WHERE page_id = :p", p=P2).scalar() == 0
    assert sql("SELECT token_encrypted FROM pages WHERE id = :p", p=P2).scalar() is None


def test_pausing_one_page_stops_only_it(two_pages):
    flow.make_catalog(hello(PAGE, "Hi from LK"))
    flow.make_catalog(hello(P2, "Hi from IN"), page_id=P2)
    with transaction() as session:
        assert pages.pause(session, P2, flow.flow_user())
    post(wh.text("u1", "hello there"))
    post(wh.text("u1", "hello there", page_id=P2))
    flow.run_jobs("decide", "send", pages=BOTH)
    assert sent(two_pages) == [("tok-one", "Hi from LK")]
    assert open_handoff_reasons("u1", P2) == ["MANUAL_PAUSE"]


def test_a_pages_blocker_hands_off_only_its_own_queued_replies():
    flow.make_catalog(hello(PAGE, "Hi from LK"))
    flow.make_catalog(hello(P2, "Hi from IN"), page_id=P2)
    post(wh.text("u1", "hello there"))
    post(wh.text("u1", "hello there", page_id=P2))
    flow.run_jobs("decide", pages=BOTH)
    with transaction() as session:
        blockers.open_blocker(session, "META_AUTH", "test", page_id=P2)
    job = sql("SELECT id FROM jobs WHERE kind = 'blocker_handoff' ORDER BY id DESC").scalar()
    tasks.run_job(job)
    assert outbound("u1").status == "queued"
    assert outbound("u1", P2).status == "cancelled"


def test_a_refused_token_pauses_only_that_page(two_pages):
    flow.make_catalog(hello(P2, "Hi from IN"), page_id=P2)
    two_pages.script({"path": "/me/messages", "code": 190})  # the token was revoked
    post(wh.text("u1", "hello there", page_id=P2))
    flow.run_jobs("decide", "send", pages=(P2,))
    row = sql("SELECT kind, page_id FROM automation_blockers WHERE resolved_at IS NULL").one()
    assert (row.kind, row.page_id) == ("META_AUTH", P2)
    with transaction() as session:
        assert blockers.paused(session, PAGE) is None


def test_labels_use_each_pages_own_ids_and_token(two_pages):
    two_pages.configure(labels=["Human Needed"])
    from app.tools import labels as label_tool

    assert label_tool.sync(P2)["mapped"] >= 1
    ids = dict(sql("SELECT label_key, graph_label_id FROM page_labels WHERE page_id = :p",
                   p=P2).all())  # fmt: skip
    post(wh.text("u9", "nothing matches", page_id=P2))
    flow.run_jobs("decide", "label_sync", pages=(P2,))
    [call] = two_pages.calls("/label")
    assert call["path"].endswith(f"/{ids['HUMAN_NEEDED']}/label")
    assert call["headers"]["authorization"] == "Bearer tok-two"


def test_added_language_menu_alphabet_and_variant(two_pages):
    """T19: an admin adds Tamil, a Page uses it, and its variant is sent."""
    user = flow.flow_user()
    with transaction() as session:
        pages.add_language(session, "ta", "Tamil", "தமிழ்", "Taml", user)
    with transaction() as session:
        pages.update_page(session, P2, user, name="Shop IN", languages=["en", "ta"],
                          model_languages=[], human_label="Talk to us",
                          start_message_key=None)  # fmt: skip
    flow.make_catalog({"T_TA": {
        "variants": {"en": {"text": "Hello"}, "ta": {"text": "வணக்கம் {first_name}",
                                                       "text_no_name": "வணக்கம்"}},
        "triggers": [{"phrase": "வணக்கம்"}],
    }}, page_id=P2)  # fmt: skip
    post(wh.text("u1", "வணக்கம்", page_id=P2))
    flow.run_jobs("decide", "send", pages=(P2,))
    assert decisions("u1", P2)[-1].language == "ta"  # recognized by its alphabet
    assert sent(two_pages)[-1] == ("tok-two", "வணக்கம்")
    assert conv("u1", P2).language == "ta"
    # The menu offers it on that Page; a tap selects it there and nowhere else.
    post(wh.postback("u2", "MENU:LANG:ta", page_id=P2))
    post(wh.postback("u2", "MENU:LANG:ta"))
    flow.run_jobs("decide", pages=BOTH)
    assert conv("u2", P2).language == "ta"
    assert conv("u2").language is None and decisions("u2")[-1].handoff_reason == "NO_MATCH"


def test_with_the_ai_off_for_a_language_no_model_call_is_made(monkeypatch):
    monkeypatch.setattr(get_settings(), "mode", "live")
    flow.make_catalog({"T_M": {"variants": {"en": {"text": "x"}}, "model_available": True,
                               "description": "Answers questions about getting started."}},
                      page_id=P2)  # fmt: skip
    sql("UPDATE pages SET model_languages = '{}' WHERE id = :p", p=P2)
    post(wh.text("u1", "how do i get started with this please", page_id=P2))
    flow.run_jobs("decide", pages=(P2,))
    assert decisions("u1", P2)[-1].handoff_reason == "NO_MATCH"
    with transaction() as session:
        assert session.query(ModelAttempt).count() == 0


def test_a_new_page_is_connected_quiet_and_heard(two_pages):
    two_pages.configure(tokens={"tok-three": {"id": "300000000000007", "name": "Shop UK"}})
    page_id = pages.add_page("tok-three", flow.flow_user())
    assert page_id in pages.connected_ids()
    row = sql("SELECT * FROM pages WHERE id = :p", p=page_id).one()
    assert decrypt(row.token_encrypted) == "tok-three"
    with transaction() as session:
        assert blockers.paused(session, page_id) == "BUDGET_PAUSED"  # NO_CAP until a cap
    with pytest.raises(pages.PageError, match="already connected"):
        pages.add_page("tok-three", flow.flow_user())


def test_a_page_answered_through_the_browser_is_not_connected_twice(two_pages):
    two_pages.configure(tokens={"tok-four": {"id": "300000000000008", "name": "Web Shop"}})
    flow.add_page("fbweb:300000000000008", "Web Shop", channel="fbweb")
    with pytest.raises(pages.PageError, match="through the browser"):
        pages.add_page("tok-four", flow.flow_user())
    assert sql("SELECT count(*) FROM pages WHERE id = '300000000000008'").scalar() == 0


def test_a_replaced_token_is_used_at_once():
    assert meta_graph.graph(P2).client.headers["authorization"] == "Bearer tok-two"
    sql("UPDATE pages SET token_encrypted = :t WHERE id = :p", t=encrypt("tok-new"), p=P2)
    assert meta_graph.graph(P2).client.headers["authorization"] == "Bearer tok-new"
    assert meta_graph.graph("no-such-page").client.headers["authorization"] == "Bearer "


def test_the_webhook_asks_meta_to_retry_when_the_page_list_cannot_be_read(monkeypatch):
    from app.webhook import main as webhook_main

    def down(*_):
        raise ConnectionError("database down")

    monkeypatch.setattr(webhook_main, "connected_ids", down)
    raw, headers = wh.signed(wh.event(wh.text("u1", "hi")))
    assert flow.client.post(webhook_main.PATH, content=raw, headers=headers).status_code == 503


def test_copy_a_message_to_another_page():
    from app.messages import versions

    user = flow.flow_user()
    with transaction() as session:
        pages.add_language(session, "ta", "Tamil", "தமிழ்", "Taml", user)
        pages.update_page(
            session, P2, user, name="Shop IN", languages=["en", "ta"], model_languages=[],
            human_label="Talk", start_message_key=None,
        )  # fmt: skip
    button = {"button_id": "T_CP_BTN", "labels": {"si": "අ", "en": "Go"}, "target_key": "T_CP"}
    ids = flow.make_catalog({"T_CP": {
        "variants": {"si": {"text": "සිංහල"}, "en": {"text": "English"}}, "buttons": [button],
    }})  # fmt: skip
    with transaction() as session:
        copy = versions.copy_message(session, ids["T_CP"], P2, user)
        copy_id = copy.id
    row = sql("SELECT m.page_id, m.key, m.status, v.variants, v.buttons FROM messages m "
              "JOIN message_versions v ON v.id = m.current_version_id WHERE m.id = :i",
              i=copy_id).one()  # fmt: skip
    assert (row.page_id, row.key, row.status) == (P2, "T_CP", "disabled")
    assert row.variants == {"en": {"text": "English"}}  # Sinhala is not a language of Shop IN
    assert row.buttons[0]["labels"] == {"en": "Go"}
    with transaction() as session, pytest.raises(versions.InvalidMessage, match="already exists"):
        versions.copy_message(session, ids["T_CP"], P2, user)
    with transaction() as session, pytest.raises(versions.InvalidMessage, match="another Page"):
        versions.copy_message(session, ids["T_CP"], PAGE, user)


def test_the_spreadsheet_follows_the_pages_languages():
    import csv
    import io

    from app.tools import messages_csv

    user = flow.flow_user()
    with transaction() as session:
        pages.add_language(session, "ta", "Tamil", "தமிழ்", "Taml", user)
        pages.update_page(
            session, P2, user, name="Shop IN", languages=["en", "ta"], model_languages=[],
            human_label="Talk", start_message_key=None,
        )  # fmt: skip
    text = (
        "key,name,en_text,ta_text,buttons\n"
        'T_SHEET,Sheet,Hello,வணக்கம்,"T_SHEET_BTN | T_SHEET | Go | போ"\n'
    )
    with transaction() as session:
        [change] = messages_csv.import_csv(session, P2, text, user)
        exported = messages_csv.export_csv(session, P2)
    assert change.outcome == "new"
    header, *rows = list(csv.reader(io.StringIO(exported)))
    assert "ta_text" in header and "si_text" not in header  # Shop IN has no Sinhala
    row = dict(zip(header, next(r for r in rows if r[0] == "T_SHEET"), strict=True))
    assert (row["en_text"], row["ta_text"]) == ("Hello", "வணக்கம்")
    assert row["buttons"] == "T_SHEET_BTN | T_SHEET | Go | போ"
    with transaction() as session, pytest.raises(Exception, match="unknown columns: si_text"):
        messages_csv.import_csv(session, P2, "key,si_text\nT_SHEET,x\n", user)


def test_shadow_mode_tries_a_page_whose_ai_is_off(monkeypatch):
    from app.routing import shadow

    queued = []
    monkeypatch.setattr(get_settings(), "mode", "shadow")
    monkeypatch.setattr(shadow, "enqueue", queued.append)
    flow.make_catalog({"T_M": {"variants": {"en": {"text": "x"}}, "model_available": True,
                               "description": "Answers questions about getting started."}},
                      page_id=P2)  # fmt: skip
    sql("UPDATE pages SET model_languages = '{}' WHERE id = :p", p=P2)  # a new Page: AI off
    post(wh.text("u1", "how do i get started with this please", page_id=P2))
    flow.run_jobs("decide", pages=(P2,))
    assert decisions("u1", P2)[-1].handoff_reason == "NO_MATCH"  # as rules only would
    assert len(queued) == 1  # but the model is tried in the background (design §10.5)


def test_removing_a_page_ends_its_blockers_and_stops_its_queued_replies(two_pages):
    flow.make_catalog(hello(P2, "Hi from IN"), page_id=P2)
    user = flow.flow_user()
    post(wh.text("u1", "hello there", page_id=P2))
    flow.run_jobs("decide", pages=(P2,))
    assert outbound("u1", P2).status == "queued"
    with transaction() as session:
        blockers.open_blocker(session, "META_PERMISSION", "test", user, P2)
        pages.remove_page(session, P2, user)
    active = "SELECT count(*) FROM automation_blockers WHERE page_id = :p AND resolved_at IS NULL"
    assert sql(active, p=P2).scalar() == 0  # nothing left that no screen could clear
    flow.run_jobs("send", pages=(P2,))
    assert two_pages.calls("/me/messages") == []  # the send gate stops it (PAGE-04)
    assert outbound("u1", P2).status == "cancelled"


def test_a_language_cannot_take_an_alphabet_another_language_on_its_page_uses():
    user = flow.flow_user()
    with transaction() as session:
        pages.add_language(session, "ta", "Tamil", "தமிழ்", "Taml", user)
        pages.update_page(
            session, P2, user, name="Shop IN", languages=["si", "ta"], model_languages=[],
            human_label="Talk", start_message_key=None,
        )  # fmt: skip
    with transaction() as session, pytest.raises(pages.PageError, match="Shop IN"):
        pages.update_language(session, "ta", "Tamil", "தமிழ்", "Sinh", user)
    with transaction() as session, pytest.raises(pages.PageError, match="already in the list"):
        pages.add_language(session, "si-latn", "Singlish", "S", None, user)  # capitals do not count


def test_a_start_message_must_be_enabled():
    from app.messages import versions

    user = flow.flow_user()
    ids = flow.make_catalog({"T_START": {"variants": {"en": {"text": "Hi"}}}}, page_id=P2)
    with transaction() as session:
        versions.disable(session, ids["T_START"], user)
    with transaction() as session, pytest.raises(pages.PageError, match="enabled message"):
        pages.update_page(
            session, P2, user, name="Shop IN", languages=["en"], model_languages=[],
            human_label="Talk", start_message_key="T_START",
        )  # fmt: skip


def test_a_default_language_must_be_one_of_the_pages_languages():
    user = flow.flow_user()
    common = {"name": "Shop IN", "model_languages": [], "human_label": "Talk",
              "start_message_key": None}  # fmt: skip
    with transaction() as session, pytest.raises(pages.PageError, match="default language"):
        pages.update_page(session, P2, user, languages=["en"], default_language="si", **common)
    with transaction() as session:
        both = ["en", "si"]
        pages.update_page(session, P2, user, languages=both, default_language="si", **common)
    assert sql("SELECT default_language FROM pages WHERE id = :p", p=P2).scalar() == "si"
    with transaction() as session:
        pages.update_page(session, P2, user, languages=["en"], default_language="", **common)
    assert sql("SELECT default_language FROM pages WHERE id = :p", p=P2).scalar() is None


def test_a_replaced_token_closes_the_old_client():
    old = meta_graph.graph(P2)
    sql("UPDATE pages SET token_encrypted = :t WHERE id = :p", t=encrypt("tok-next"), p=P2)
    new = meta_graph.graph(P2)
    assert new is not old and old.client.is_closed and not new.client.is_closed
    assert meta_graph.graph(P2) is new  # kept while the token stays


def test_demo_clear_removes_demo_rows_from_before_pages(monkeypatch):
    from app.budget.periods import current_period
    from app.tools import demo

    user = flow.flow_user()
    ids = flow.make_catalog({"DEMO_OLD": {"variants": {"en": {"text": "old demo"}}}})
    with transaction() as session:
        period = current_period(session, PAGE, lock=True)
        period.settled_micro = 1_000
        session.add(ModelAttempt(request_id=__import__("uuid").uuid4(), period_id=period.id,
                                 purpose="live", model=demo.MODEL, price_version="demo",
                                 reserved_micro=10, cost_micro=400, state="settled"))  # fmt: skip
    with transaction() as session:
        demo.clear(session)
    assert sql("SELECT count(*) FROM messages WHERE id = :i", i=ids["DEMO_OLD"]).scalar() == 0
    settled = sql("SELECT settled_micro FROM budget_periods WHERE page_id = :p AND "
                  "period_start <= now() AND period_end > now()", p=PAGE).scalar()  # fmt: skip
    assert settled == 600
    del user
