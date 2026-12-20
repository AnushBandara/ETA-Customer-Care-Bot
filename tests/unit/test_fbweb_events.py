"""Bubbles read in Business Suite become intake events (design §33, plan §4.2)."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.fbweb import is_fbweb_page, uses_graph
from app.fbweb.events import ChatRead, to_events

NOW = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
PAGE = "fbweb:1078683011987726"


def chat(*bubbles, name="Nimal Perera"):
    return ChatRead(psid="2001", name=name, bubbles=list(bubbles))


def test_each_bubble_kind():
    events = to_events(PAGE, chat(
        {"mid": "mid.$a", "dir": "in", "text": "hello"},
        {"mid": "mid.$b", "dir": "in", "text": "", "attach": ["image"]},
        {"mid": "mid.$c", "dir": "in", "text": ""},
        {"mid": "mid.$d", "dir": "out", "text": "hi", "from_bot": True},
        {"mid": "mid.$e", "dir": "out", "text": "staff here"},
    ), NOW)  # fmt: skip
    kinds = ["text", "attachment", "attachment", "echo_bot", "echo_staff"]
    assert [e.kind for e in events] == kinds
    assert events[0].actionable and events[0].direction == "in"
    assert events[1].attachment_types == ["image"]
    assert events[2].attachment_types == ["unknown"]
    assert not events[3].actionable and events[3].direction == "out"
    assert events[0].source_key == "web:mid.$a" and events[0].mid == "mid.$a"
    assert events[0].page_id == PAGE and events[0].psid == "2001"


def test_order_kept_and_first_name():
    events = to_events(PAGE, chat(
        {"mid": "mid.$a", "dir": "in", "text": "one"},
        {"mid": "mid.$b", "dir": "in", "text": "two"},
    ), NOW)  # fmt: skip
    assert events[0].meta_ts < events[1].meta_ts
    assert events[0].first_name == "Nimal"
    blank = to_events(PAGE, chat({"mid": "mid.$a", "dir": "in", "text": "x"}, name=" "), NOW)
    assert blank[0].first_name is None


def test_temporary_ids_and_bad_direction_skipped():
    events = to_events(PAGE, chat(
        {"mid": "1734690000000", "dir": "out", "text": "just sent"},
        {"mid": "mid.$a", "dir": "sideways", "text": "?"},
    ), NOW)  # fmt: skip
    assert events == []


def test_limits():
    with pytest.raises(ValidationError):
        ChatRead(psid="", bubbles=[])
    with pytest.raises(ValidationError):
        chat(*[{"mid": f"mid.${n}", "dir": "in", "text": "x"} for n in range(51)])


def test_channel_helpers():
    assert is_fbweb_page(PAGE) and not is_fbweb_page("123")
    assert uses_graph("123")
    assert not uses_graph(PAGE) and not uses_graph("tg:5")
