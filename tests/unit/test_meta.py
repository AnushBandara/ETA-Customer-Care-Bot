"""Webhook signature and parsing (design §7.1, §7.2, plan S5.6)."""

from datetime import UTC, datetime

import pytest

from app.meta.parse import to_events
from app.meta.signature import verify
from tests.support import webhook as wh

PAGE, APP = wh.TEST_PAGE_ID, wh.TEST_APP_ID
TS = 1_700_000_000_123


# --- signature -----------------------------------------------------------------------------


def test_valid_signature():
    raw = b'{"object":"page"}'
    assert verify(raw, wh.sign(raw), wh.TEST_APP_SECRET)


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "sha1=abc",
        "sha256=",
        "sha256=" + "0" * 64,
        wh.sign(b"other body"),
        wh.sign(b"{}", "wrong-secret"),
        "sha256=ünïcode",
    ],
)
def test_invalid_signature(header):
    assert not verify(b"{}", header, wh.TEST_APP_SECRET)


def test_no_secret_never_verifies():
    assert not verify(b"{}", wh.sign(b"{}", ""), "")


# --- parsing ---------------------------------------------------------------------------------


def parse(*items, page_id=PAGE, ignored=frozenset()):
    return to_events(wh.event(*items, page_id=page_id), PAGE, APP, ignored)


def one(item, **kwargs):
    [ev] = parse(item, **kwargs)
    return ev


def test_text():
    ev = one(wh.text("u1", "හලෝ", mid="m1", ts=TS))
    assert (ev.page_id, ev.psid, ev.source_key, ev.kind, ev.direction, ev.actionable) == (
        PAGE,
        "u1",
        "m1",
        "text",
        "in",
        True,
    )
    assert (ev.text, ev.mid, ev.payload, ev.referral) == ("හලෝ", "m1", None, None)
    assert ev.meta_ts == datetime(2023, 11, 14, 22, 13, 20, 123000, tzinfo=UTC)


def test_quick_reply():
    ev = one(wh.quick_reply("u1", "LANG:si", "සිංහල", mid="m2"))
    assert (ev.kind, ev.source_key, ev.payload, ev.text, ev.actionable) == (
        "quick_reply",
        "m2",
        "LANG:si",
        "සිංහල",
        True,
    )


@pytest.mark.parametrize(
    "types", [("image",), ("audio",), ("video",), ("file",), ("image", "file")]
)
def test_attachment_of_any_type(types):
    ev = one(wh.attachment("u1", types, mid="m3"))
    assert (ev.kind, ev.source_key, ev.attachment_types, ev.actionable) == (
        "attachment",
        "m3",
        list(types),
        True,
    )


def test_image_with_caption_is_an_attachment():
    ev = one(wh.attachment("u1", ("image",), "this one?"))
    assert (ev.kind, ev.text) == ("attachment", "this one?")


def test_postback_with_mid():
    ev = one(wh.postback("u1", "MENU:HUMAN", "Talk to a person", mid="m4"))
    assert (ev.kind, ev.source_key, ev.payload, ev.text, ev.actionable) == (
        "postback",
        "m4",
        "MENU:HUMAN",
        "Talk to a person",
        True,
    )


def test_postback_without_mid_uses_a_stable_fingerprint():
    first = one(wh.postback("u1", "GET_STARTED", mid=False, ts=TS))
    again = one(wh.postback("u1", "GET_STARTED", mid=False, ts=TS))
    other = one(wh.postback("u1", "GET_STARTED", mid=False, ts=TS + 1))
    assert first.source_key == again.source_key != other.source_key
    assert len(first.source_key) == 64 and first.mid is None


def test_standalone_referral_is_recorded_not_actionable():
    ev = one(wh.referral("u1", ref="promo", ad_id="300000000000003", ts=TS))
    assert (ev.kind, ev.actionable, ev.direction, ev.payload) == ("referral", False, "in", "promo")
    assert ev.referral == {
        "ref": "promo",
        "source": "ADS",
        "type": "OPEN_THREAD",
        "ad_id": "300000000000003",
        "at": "2023-11-14T22:13:20.123000+00:00",
    }
    assert ev.source_key == one(wh.referral("u1", ref="promo", ts=TS)).source_key
    assert ev.source_key != one(wh.referral("u1", ref="other", ts=TS)).source_key


def test_numeric_ad_id_is_kept_as_a_string():
    item = wh.referral("u1")
    item["referral"]["ad_id"] = 300000000000003
    assert one(item).referral["ad_id"] == "300000000000003"


def test_referral_on_a_message_or_postback():
    item = wh.text("u1", "hi")
    item["referral"] = {"ref": "ad1", "source": "ADS", "ad_id": "7"}
    assert one(item).referral["ad_id"] == "7"
    item = wh.text("u1", "hi")
    item["message"]["referral"] = {"ref": "ad2"}
    assert one(item).referral["ref"] == "ad2"
    item = wh.postback("u1", "GET_STARTED")
    item["postback"]["referral"] = {"ref": "ad3", "source": "ADS"}
    assert one(item).referral["ref"] == "ad3"


def test_message_with_only_a_referral_keeps_the_referral():
    item = wh.text("u1", "x", ts=TS)
    del item["message"]["text"]
    item["message"]["referral"] = {"ref": "ad9", "ad_id": "9"}
    ev = one(item)
    assert (ev.kind, ev.actionable, ev.payload, ev.referral["ad_id"]) == (
        "referral",
        False,
        "ad9",
        "9",
    )


def test_bot_echo():
    ev = one(wh.bot_echo("u1", "reply", metadata="42", mid="m5"))
    assert (ev.kind, ev.psid, ev.direction, ev.actionable, ev.echo_metadata, ev.app_id) == (
        "echo_bot",
        "u1",
        "out",
        False,
        "42",
        APP,
    )


def test_staff_echo():
    ev = one(wh.staff_echo("u1", "staff here", mid="m6"))
    assert (ev.kind, ev.psid, ev.source_key, ev.actionable, ev.app_id) == (
        "echo_staff",
        "u1",
        "m6",
        False,
        wh.INBOX_APP_ID,
    )


def test_echo_without_app_id_is_staff():
    item = wh.staff_echo("u1", "from the phone app")
    del item["message"]["app_id"]
    assert one(item).kind == "echo_staff"


def test_ignored_echo_app():
    ev = one(wh.staff_echo("u1", "auto", app_id="999"), ignored=frozenset({"999"}))
    assert (ev.kind, ev.actionable) == ("echo_other", False)


@pytest.mark.parametrize(
    "extra",
    [
        {"delivery": {"mids": ["m1"], "watermark": 1}},
        {"read": {"watermark": 1}},
        {"reaction": {"mid": "m1", "action": "react", "emoji": "x"}},
    ],
)
def test_delivery_read_and_reaction_are_ignored(extra):
    item = {"sender": {"id": "u1"}, "recipient": {"id": PAGE}, "timestamp": TS, **extra}
    assert parse(item) == []


def test_message_with_nothing_usable_is_ignored():
    item = wh.text("u1", "x")
    del item["message"]["text"]
    assert parse(item) == []


def test_other_page_is_ignored():
    assert parse(wh.text("u1", "hi", page_id="999"), page_id="999") == []
    # An item inside our entry that is addressed to another Page.
    assert parse(wh.text("u1", "hi", page_id="999")) == []
    assert parse(wh.staff_echo("u1", "x", page_id="999")) == []


def test_invalid_item_is_skipped_and_the_rest_kept():
    bad = {"sender": {"id": "u1"}, "timestamp": "not a time"}
    events = parse(bad, wh.text("u1", "ok"))
    assert [e.text for e in events] == ["ok"]


def test_batch_keeps_order_across_entries():
    body = wh.event(wh.text("u1", "a"), wh.text("u2", "b"))
    body["entry"].append(wh.event(wh.text("u3", "c"))["entry"][0])
    assert [e.text for e in to_events(body, PAGE, APP)] == ["a", "b", "c"]


@pytest.mark.parametrize("body", [{}, {"object": "user", "entry": []}, [], "x", None])
def test_not_a_page_body_raises(body):
    with pytest.raises(ValueError, match="not a Page webhook"):
        to_events(body, PAGE, APP)
