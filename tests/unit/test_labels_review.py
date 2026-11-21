"""Label, review, and setup-tool pieces that need no database (plan S10). The flow is in
tests/integration/test_labels_review.py.
"""

from types import SimpleNamespace

import httpx
import pytest

from app.handoff import labels
from app.jobs.celery_app import app as celery
from app.jobs.tasks import HANDLERS
from app.meta import graph as meta_graph
from app.review import review
from app.tools import labels as labels_tool
from app.tools import messenger_profile


@pytest.mark.parametrize(
    ("key", "label"),
    [("label:5:HUMAN_NEEDED:2", "HUMAN_NEEDED"), ("label:5:LINK_SENT:1:r1700000000", "LINK_SENT")],
)
def test_label_key_from_the_job(key, label):
    assert labels.label_key(SimpleNamespace(idempotency_key=key)) == label


def test_label_sync_is_registered_for_every_worker():
    assert HANDLERS["label_sync"] is labels.handle_label_sync
    assert "app.handoff.labels" in celery.conf.include
    assert "app.handoff.labels.reconcile_labels" in celery.tasks


# --- review sampling -----------------------------------------------------------------------


@pytest.fixture
def review_settings(monkeypatch):
    values = {}
    monkeypatch.setattr(
        review, "get_setting", lambda s, key, default=None: values.get(key, default)
    )
    monkeypatch.setattr(review, "get_int_setting", lambda s, key, default: values.get(key, default))
    return values


class InsertSession:
    def __init__(self):
        self.inserts = 0

    def scalar(self, statement):
        self.inserts += 1
        return self.inserts


def created(count: int) -> int:
    session = InsertSession()
    return sum(review.create_for(session, SimpleNamespace(id=n)) for n in range(count))


@pytest.mark.parametrize("mode", ["all", None, "weird"])
def test_every_reply_is_reviewed_unless_sampling(review_settings, mode):
    review_settings.update(review_mode=mode, review_sample_percent=0)
    assert created(50) == 50


def test_sample_mode_at_20_percent_over_500_sends(review_settings):
    review_settings.update(review_mode="sample", review_sample_percent=20)
    assert 60 <= created(500) <= 140  # 100 expected; random sampling stays inside this range


@pytest.mark.parametrize(("percent", "expected"), [(0, 0), (100, 50)])
def test_sample_mode_edges(review_settings, percent, expected):
    review_settings.update(review_mode="sample", review_sample_percent=percent)
    assert created(50) == expected


def test_a_duplicate_item_is_not_created_twice():
    class Existing:
        def scalar(self, statement):
            return None  # ON CONFLICT DO NOTHING returned no row

    assert review.create_for(Existing(), SimpleNamespace(id=1)) is False


# --- Messenger profile -----------------------------------------------------------------------


BUILTIN_MENU = [("si", "සිංහල"), ("si-Latn", "Singlish"), ("en", "English")]


def test_profile_defaults():
    body = messenger_profile.build("Talk to a person", BUILTIN_MENU, None)
    assert body["get_started"] == {"payload": "GET_STARTED"}
    assert [m["payload"] for m in body["persistent_menu"][0]["call_to_actions"]] == [
        "MENU:HUMAN",
        "MENU:LANG:si",
        "MENU:LANG:si-Latn",
        "MENU:LANG:en",
    ]
    assert "ice_breakers" not in body


def test_profile_menu_follows_the_pages_languages():
    # A Page with an added language gets a menu item for it, in the Page's order (LANG-03).
    body = messenger_profile.build("Talk to us", [("en", "English"), ("ta", "தமிழ்")], None)
    actions = body["persistent_menu"][0]["call_to_actions"]
    assert [(m["title"], m["payload"]) for m in actions] == [
        ("Talk to us", "MENU:HUMAN"), ("English", "MENU:LANG:en"), ("தமிழ்", "MENU:LANG:ta"),
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("human", "languages", "breakers", "error"),
    [
        ("", BUILTIN_MENU, None, "menu label human"),
        ("Talk", [("en", "x" * 31)], None, "menu label en"),
        ("Talk", [(f"l{i}", "x") for i in range(20)], None, "at most 19 languages"),
        ("Talk", BUILTIN_MENU, "x", "ice_breakers"),
        ("Talk", BUILTIN_MENU, [{"question": "q", "payload": "GET_STARTED"}] * 5, "ice_breakers"),
        ("Talk", BUILTIN_MENU, [{"question": "", "payload": "GET_STARTED"}], "question"),
        ("Talk", BUILTIN_MENU, [{"question": "q" * 81, "payload": "GET_STARTED"}], "question"),
        ("Talk", BUILTIN_MENU, [{"question": "q", "payload": "MENU:HUMAN"}], "payload"),
        ("Talk", BUILTIN_MENU, ["not a mapping"], "question"),
    ],
)
def test_profile_rejects_bad_settings(human, languages, breakers, error):
    with pytest.raises(messenger_profile.ProfileError, match=error):
        messenger_profile.build(human, languages, breakers)


# --- label paging ----------------------------------------------------------------------------


class PagedGraph:
    def __init__(self, pages):
        self.pages = pages
        self.afters = []

    def list_labels(self, after=None):
        self.afters.append(after)
        return httpx.Response(200, json=self.pages[len(self.afters) - 1])


def test_page_labels_follows_the_cursor(monkeypatch):
    graph = PagedGraph(
        [
            {
                "data": [{"id": "1", "page_label_name": "A"}],
                "paging": {"cursors": {"after": "c1"}, "next": "https://graph/next"},
            },
            {"data": [{"id": "2", "page_label_name": "B"}], "paging": {"cursors": {"after": "c2"}}},
        ]
    )
    monkeypatch.setattr(meta_graph, "graph", lambda page_id: graph)
    assert labels_tool.page_labels("P1") == {"A": "1", "B": "2"}
    assert graph.afters == [None, "c1"]


def test_page_labels_gives_up_on_endless_pages(monkeypatch):
    page = {"data": [], "paging": {"cursors": {"after": "c"}, "next": "https://graph/next"}}
    monkeypatch.setattr(meta_graph, "graph", lambda page_id: PagedGraph([page] * 100))
    with pytest.raises(labels_tool.SyncError, match="too many"):
        labels_tool.page_labels("P1")


@pytest.mark.parametrize(
    "response",
    [httpx.Response(200, text="not json"), httpx.Response(200, json=[1]), httpx.ConnectError("x")],
)
def test_bad_graph_answers_are_sync_errors(response):
    def call():
        if isinstance(response, Exception):
            raise response
        return response

    with pytest.raises(labels_tool.SyncError):
        labels_tool._call(call)


class RaisingGraph:
    def add_label(self, *args):
        raise httpx.ConnectError("down")

    remove_label = set_messenger_profile = add_label


def test_label_call_errors_become_outcomes(monkeypatch):
    monkeypatch.setattr(meta_graph, "graph", lambda page_id: RaisingGraph())
    assert isinstance(labels._apply("P1", "L1", "p1", True), httpx.ConnectError)
    assert isinstance(labels._apply("P1", "L1", "p1", False), httpx.ConnectError)


def test_profile_push_network_error(monkeypatch):
    from contextlib import contextmanager

    class OnePage:
        def get(self, *_):
            return SimpleNamespace(status="active", languages=[], menu_human_label="Talk",
                                   ice_breakers=[])  # fmt: skip

        def execute(self, *_):
            return SimpleNamespace(all=lambda: [])

    @contextmanager
    def one_page():
        yield OnePage()

    monkeypatch.setattr(meta_graph, "graph", lambda page_id: RaisingGraph())
    monkeypatch.setattr(messenger_profile, "transaction", one_page)
    with pytest.raises(messenger_profile.ProfileError, match="connect"):
        messenger_profile.push("P1")
