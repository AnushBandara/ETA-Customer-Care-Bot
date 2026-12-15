"""Every dashboard screen against the test database (plan S14.7): one render and the main
actions per page, with a role check, plus the message editor round trip. Data comes from the
demo seeder (app.tools.demo), which these tests also cover.
"""

import html
import json
import re

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.dashboard import pages_ui
from app.dashboard.main import app
from app.dashboard.users import create_user
from app.db.session import transaction
from app.jobs import tasks
from app.tools import demo
from tests.support import flow
from tests.support.flow import sql

PASSWORD = "a long screen password"
MINE = "(SELECT id FROM users WHERE email LIKE '%@screens.test')"


@pytest.fixture(autouse=True)
def screens(monkeypatch):
    monkeypatch.setattr(tasks, "publish", lambda *args: True)
    settings = sql("SELECT key, value FROM settings").all()
    had_domain = sql("SELECT 1 FROM allowed_link_domains WHERE domain = 'example.com'").scalar()
    with flow.cleaned():
        try:
            admin = make_user("admin@screens.test", "admin")
            make_user("rep@screens.test", "rep")
            with transaction() as session:
                demo.seed(session, admin)
            yield admin
        finally:
            with transaction() as session:
                demo.clear(session)
            sql(f"DELETE FROM sessions WHERE user_id IN {MINE}")  # noqa: S608
            sql(f"DELETE FROM review_items WHERE reviewer_id IN {MINE}")  # noqa: S608
            sql(f"DELETE FROM media_files WHERE uploaded_by IN {MINE}")  # noqa: S608
            sql("DELETE FROM sensitive_terms WHERE normalized_term LIKE 'zz screen%'")
            sql("DELETE FROM allowed_link_domains WHERE domain = 'screens.example'")
            if not had_domain:
                sql("DELETE FROM allowed_link_domains WHERE domain = 'example.com'")
            sql("DELETE FROM settings")
            for key, value in settings:
                sql(
                    "INSERT INTO settings (key, value) VALUES (:k, CAST(:v AS jsonb))",
                    k=key, v=json.dumps(value),
                )  # fmt: skip
    sql("DELETE FROM users WHERE email LIKE '%@screens.test'")


def make_user(email: str, role: str) -> int:
    with transaction() as session:
        return create_user(session, email, role.title(), role, PASSWORD, None).id


def signed_in(role: str = "admin") -> TestClient:
    c = TestClient(app, base_url="https://testserver", follow_redirects=False)
    response = c.post("/login", data={"email": f"{role}@screens.test", "password": PASSWORD})
    assert response.status_code == 303
    return c


def token(c: TestClient) -> str:
    return re.search(r'name="csrf_token" value="([^"]+)"', c.get("/").text).group(1)


def post(c: TestClient, path: str, **data):
    return c.post(path, data={"csrf_token": token(c), **data})


def demo_conv(psid: str) -> int:
    return sql(
        "SELECT id FROM conversations WHERE page_id = 'demo-page' AND psid = :p", p=psid
    ).scalar()


def handoff_of(psid: str) -> int:
    return sql(
        "SELECT h.id FROM handoffs h JOIN conversations c ON c.id = h.conversation_id "
        "WHERE c.page_id = 'demo-page' AND c.psid = :p",
        p=psid,
    ).scalar()


# --- Overview ------------------------------------------------------------------------------


def test_overview_shows_metrics_and_health():
    page = signed_in("rep").get("/")
    assert page.status_code == 200
    for words in ("New conversations", "Automation rate", "Handoffs by reason", "Health",
                  "SENSITIVE_TOPIC", "120000000000001", "LINK_SENT"):  # fmt: skip
        assert words in page.text, words
    # The per-day chart: a line per series and its table view (charts.py).
    assert page.text.count('class="line series-') == 3 and "Show as a table" in page.text
    one_day = signed_in("rep").get("/?start=2026-01-01&end=2026-01-01").text
    assert "Pick two or more days" in one_day and 'class="line series-' not in one_day


@pytest.mark.parametrize(
    "query",
    ["language=si", "source=unknown", "source=120000000000001", "outcome=automated",
     "outcome=handed_off", "start=2026-01-05&end=2026-01-01", "start=bad&end=worse"],
)  # fmt: skip
def test_overview_filters(query):
    assert signed_in("rep").get(f"/?{query}").status_code == 200


def test_overview_alert_and_blocker_banners():
    sql(
        "INSERT INTO alerts (key, status, summary, first_at) "
        "VALUES ('worker_down', 'firing', 'No worker heartbeat', now())"
    )
    sql("INSERT INTO automation_blockers (kind, details) VALUES ('MANUAL_PAUSE', 'test')")
    try:
        page = signed_in("rep").get("/").text
        assert "No worker heartbeat" in page and "Automation is stopped" in page
        assert "A background worker stopped." in page  # the title, not the key worker_down
        assert "an admin paused it" in page  # the pause reason in words, not MANUAL_PAUSE
        assert "MANUAL_PAUSE" not in page
    finally:
        sql("DELETE FROM alerts WHERE key = 'worker_down'")


def test_the_header_shows_live_counts_and_the_automation_light():
    c = signed_in("rep")
    cases = sql("SELECT count(*) FROM handoffs WHERE status = 'open'").scalar()
    waiting = sql("SELECT count(*) FROM review_items WHERE status = 'open'").scalar()
    assert cases and waiting  # the demo data has both
    poll = c.get("/live")
    assert poll.status_code == 200 and poll.headers["cache-control"] == "no-store"
    assert poll.text.count('hx-swap-oob="true"') == 3
    assert re.search(rf'id="nav-queue-count"[^>]*>{cases}<span class="sr"> open cases', poll.text)
    assert re.search(rf'id="nav-reviews-count"[^>]*>{waiting}<span', poll.text)
    assert "Automation on" in poll.text and "pill-ok" in poll.text
    page = c.get("/").text  # every page carries the same parts, without the swap marker
    assert f'id="nav-queue-count" class="badge badge-alert">{cases}<' in page
    assert 'hx-get="/live"' in page and "hx-swap-oob" not in page
    sql("INSERT INTO automation_blockers (kind, details) VALUES ('MANUAL_PAUSE', 'header test')")
    try:
        stopped = c.get("/live").text
        assert "Automation stopped" in stopped and "pill-bad" in stopped
        assert "(paused by staff)" in stopped  # every Page, each by name
    finally:
        sql("DELETE FROM automation_blockers WHERE details = 'header test'")
    sql("INSERT INTO automation_blockers (kind, details, page_id) VALUES "
        "('MANUAL_PAUSE', 'header test', :p)", p=demo.PAGE)  # fmt: skip
    try:
        stopped = c.get("/live").text
        assert 'title="Stopped on Demo Page (paused by staff)"' in stopped  # only that Page
    finally:
        sql("DELETE FROM automation_blockers WHERE details = 'header test'")


def test_a_header_count_of_zero_is_hidden_and_a_huge_one_is_capped():
    from app.dashboard.templating import templates

    badge = templates.env.from_string(
        '{% from "_ui.html" import badge %}{{ badge("b", n, "open") }}'
    )
    assert badge.render(n=0) == '<span id="b" class="badge"></span>'  # the CSS hides an empty badge
    assert ">99+<" in badge.render(n=250) and ">7<" in badge.render(n=7)


# --- Queue and conversations ---------------------------------------------------------------


def test_queue_lists_open_cases_oldest_first_and_filters():
    c = signed_in("rep")
    page = c.get("/queue").text
    assert page.index("Ruwan") < page.index("නිමල්")  # waiting 24 h, then 12 h
    assert "Dilini" not in page  # resolved
    assert "Ruwan" in c.get("/queue?owner=all&reason=SENSITIVE_TOPIC").text
    assert "Ruwan" not in c.get("/queue?owner=unclaimed").text
    rows = c.get("/queue?partial=1")
    assert "<html" not in rows.text and "නිමල්" in rows.text


def test_claim_resolve_and_return_from_the_queue():
    c = signed_in("rep")
    handoff = handoff_of("demo-2")
    assert post(c, f"/handoffs/{handoff}/claim", next="/queue").headers["location"] == "/queue"
    rep = sql("SELECT id FROM users WHERE email = 'rep@screens.test'").scalar()
    assert sql("SELECT assignee_id FROM handoffs WHERE id = :i", i=handoff).scalar() == rep
    assert "You" in c.get("/queue?owner=me").text
    response = post(c, f"/handoffs/{handoff}/return", next="https://evil.example/")
    assert response.headers["location"] == "/queue"  # never off-site
    row = sql("SELECT status, resolution FROM handoffs WHERE id = :i", i=handoff).one()
    assert tuple(row) == ("resolved", "returned_to_bot")
    other = handoff_of("demo-4")
    post(c, f"/handoffs/{other}/resolve")
    resolution = sql("SELECT resolution FROM handoffs WHERE id = :i", i=other).scalar()
    assert resolution == "resolved_paused"


@pytest.mark.parametrize(("q", "psid"), [("Kamal", "demo-1"), ("kam", "demo-1"), ("නිමල්", "demo-2")])
def test_conversation_search_by_name(q, psid):
    page = signed_in("rep").get("/conversations", params={"q": q}).text
    assert f'href="/conversations/{demo_conv(psid)}"' in page


def test_conversation_search_by_reference_and_wildcards():
    c = signed_in("rep")
    conv = demo_conv("demo-3")
    for q in (str(conv), f"C{conv}", f"#{conv}"):
        assert f'href="/conversations/{conv}"' in c.get("/conversations", params={"q": q}).text
    assert "No conversations found" in c.get("/conversations", params={"q": "%_"}).text


def test_conversation_timeline():
    c = signed_in("rep")
    page = c.get(f"/conversations/{demo_conv('demo-1')}").text
    for words in ("hello demo", "Hari Kamal, app eka ona da?", "DEMO_WELCOME v1", "LINK_SENT",
                  "Decision</strong> rule", "can be partial"):  # fmt: skip
        assert words in page, words
    page = c.get(f"/conversations/{demo_conv('demo-2')}").text
    assert "Staff will help you here." in page and "image" in page and "SENSITIVE_TOPIC" in page
    assert c.get("/conversations/999999999").status_code == 404


def test_delete_customer_data():
    conv = demo_conv("demo-1")  # Kamal: a name, a first ad, texts, and a named reply
    path = f"/conversations/{conv}/delete-data"
    counts = "SELECT (SELECT count(*) FROM events WHERE conversation_id = :c), " \
             "(SELECT count(*) FROM outbound_messages WHERE conversation_id = :c)"  # fmt: skip
    before = sql(counts, c=conv).one()
    rep, admin = signed_in("rep"), signed_in("admin")
    assert "Delete customer data" not in rep.get(f"/conversations/{conv}").text
    assert "Delete customer data" in admin.get(f"/conversations/{conv}").text
    assert post(rep, path, confirm="yes").status_code == 403
    assert post(admin, path).status_code == 400  # the box was not ticked
    assert sql("SELECT first_name FROM conversations WHERE id = :c", c=conv).scalar() == "Kamal"

    assert post(admin, path, confirm="yes").status_code == 303
    row = sql("SELECT * FROM conversations WHERE id = :c", c=conv).one()
    assert row.first_name is None and row.first_referral == {"ad_id": "120000000000001"}
    texts = sql("SELECT text FROM events WHERE conversation_id = :c", c=conv).scalars().all()
    replies = sql(
        "SELECT rendered_text FROM outbound_messages WHERE conversation_id = :c", c=conv
    ).scalars().all()  # fmt: skip
    assert set(texts) == {None} and set(replies) == {None}
    assert sql(counts, c=conv).one() == before  # rows and counts stay
    audit = sql(
        "SELECT actor_id, details FROM audit_log WHERE action = 'customer_data_delete' "
        "AND target_id = :c", c=str(conv),
    ).one()  # fmt: skip
    assert audit.details == {
        "events": 1, "outbound_messages": 1, "conversations": 1, "milestones": 0, "decisions": 0,
        "review_items": 0,
    }  # fmt: skip
    page = admin.get(f"/conversations/{conv}").text
    assert "Kamal" not in page and "hello demo" not in page
    other = demo_conv("demo-4")
    assert sql("SELECT first_name FROM conversations WHERE id = :c", c=other).scalar() == "Ruwan"
    assert post(admin, "/conversations/999999999/delete-data", confirm="yes").status_code == 404


def test_record_a_milestone_and_refresh_the_name():
    c = signed_in("rep")
    conv = demo_conv("demo-3")
    response = post(c, f"/conversations/{conv}/milestones", kind="DOWNLOAD_REPORTED",
                    evidence="Screenshot of the installed app")  # fmt: skip
    assert response.status_code == 303
    row = sql(
        "SELECT * FROM milestones WHERE conversation_id = :c AND kind = 'DOWNLOAD_REPORTED'", c=conv
    ).one()
    assert row.evidence == "Screenshot of the installed app" and row.recorded_by
    path = f"/conversations/{conv}/milestones"
    assert post(c, path, kind="LINK_SENT", evidence="x").status_code == 400  # system-set
    assert post(c, path, kind="DOWNLOAD_REPORTED").status_code == 400  # no evidence
    missing = "/conversations/999999999/milestones"
    assert post(c, missing, kind="APP_DOWNLOADED", evidence="x").status_code == 404
    assert post(c, f"/conversations/{conv}/refresh-name").status_code == 303
    jobs = sql(
        "SELECT count(*) FROM jobs WHERE kind = 'profile_fetch' AND conversation_id = :c", c=conv
    )
    assert jobs.scalar() == 1
    assert post(c, "/conversations/999999999/refresh-name").status_code == 404


def test_return_a_paused_chat_to_the_bot():
    """S19: after "Resolve" (bot paused) the chat page offers Return to bot (HND-02)."""
    c = signed_in("rep")
    conv = demo_conv("demo-4")
    post(c, f"/handoffs/{handoff_of('demo-4')}/resolve")
    assert sql("SELECT ownership FROM conversations WHERE id = :c", c=conv).scalar() == "human"
    assert f"/conversations/{conv}/return" in c.get(f"/conversations/{conv}").text
    queue = c.get("/queue").text
    assert "Paused chats" in queue and f"/conversations/{conv}/return" in queue
    back_to_queue = post(c, f"/conversations/{conv}/return", next="/queue")
    assert back_to_queue.status_code == 303 and back_to_queue.headers["location"] == "/queue"
    sql("UPDATE conversations SET ownership = 'human' WHERE id = :c", c=conv)
    assert post(c, f"/conversations/{conv}/return").status_code == 303
    row = sql("SELECT ownership, bot_resume_after FROM conversations WHERE id = :c", c=conv).one()
    assert row.ownership == "bot" and row.bot_resume_after is not None
    assert f"/conversations/{conv}/return" not in c.get(f"/conversations/{conv}").text
    assert post(c, f"/conversations/{conv}/return").status_code == 409  # the bot owns it
    assert post(c, "/conversations/999999999/return").status_code == 404


# --- Reviews -------------------------------------------------------------------------------


def review_of(psid: str) -> int:
    return sql(
        "SELECT r.id FROM review_items r JOIN outbound_messages o ON o.id = r.outbound_id "
        "JOIN conversations c ON c.id = o.conversation_id "
        "WHERE c.page_id = 'demo-page' AND c.psid = :p",
        p=psid,
    ).scalar()


def test_review_queue_and_verdicts():
    c = signed_in("rep")
    page = c.get("/reviews").text
    assert "Hari Kamal, app eka ona da?" in page
    assert "Hi, would you like the app?" not in page  # demo-3 is already reviewed
    assert "Hi, would you like the app?" in c.get("/reviews?status=done").text
    for query in ("message=DEMO_WELCOME", "language=si-Latn", "path=rule", "verdict=correct"):
        assert c.get(f"/reviews?{query}").status_code == 200
    item = review_of("demo-1")
    response = post(c, f"/reviews/{item}/verdict", verdict="wrong_language", note="Should be si")
    assert response.status_code == 303
    row = sql("SELECT status, verdict, note FROM review_items WHERE id = :i", i=item).one()
    assert tuple(row) == ("done", "wrong_language", "Should be si")
    assert post(c, f"/reviews/{item}/handoff").status_code == 303
    reasons = sql(
        "SELECT reasons FROM handoffs WHERE conversation_id = :c AND status = 'open'",
        c=demo_conv("demo-1"),
    ).scalar()
    assert "REVIEW_FLAGGED" in reasons


def test_bad_reviews_are_refused():
    c = signed_in("rep")
    item = review_of("demo-1")
    assert post(c, f"/reviews/{item}/verdict", verdict="great").status_code == 400
    assert (
        post(c, f"/reviews/{item}/verdict", verdict="correct", note="x" * 1001).status_code == 400
    )
    assert post(c, f"/reviews/{review_of('demo-3')}/handoff").status_code == 400  # it was correct
    assert post(c, "/reviews/999999999/handoff").status_code == 400


# --- Messages ------------------------------------------------------------------------------


def test_message_list_and_read_only_view_for_reps():
    c = signed_in("rep")
    page = c.get("/messages").text
    assert "DEMO_WELCOME" in page and "DEMO_LINK" in page and "Add a message" not in page
    welcome = sql("SELECT id FROM messages WHERE key = 'DEMO_WELCOME'").scalar()
    view = c.get(f"/messages/{welcome}").text
    assert "Hari {first_name}, app eka ona da?" in view and "/edit" not in view
    preview = c.get(f"/messages/{welcome}/preview").text
    assert "Hari Nimal, app eka ona da?" in preview and "Hari, app eka ona da?" in preview
    assert c.get(f"/messages/{welcome}/versions/1").status_code == 200
    for path in (f"/messages/{welcome}/edit", "/messages/new"):
        assert c.get(path).status_code == 403
    assert post(c, f"/messages/{welcome}/disable").status_code == 403


def editor_form(**changes) -> dict:
    form = {
        "name": "Screen test", "description": "", "button_rows": "1", "trigger_rows": "1",
        "v.en.text": "Hello {first_name}, see https://example.com/start",
        "v.en.text_no_name": "Hello, see https://example.com/start",
        "t0.phrase": "screen test please", "t0.language": "", "t0.after_key": "",
        "t0.window_min": "", "b0.button_id": "", "b0.target_key": "",
    }  # fmt: skip
    form.update(changes)
    return form


def message_id(response) -> int:
    return int(response.headers["location"].split("/")[2])


JPEG = b"\xff\xd8\xff\xe0" + b"j" * 40
MP3 = b"ID3\x04" + b"a" * 40


def post_files(c: TestClient, path: str, files: list, **data):
    return c.post(path, data={"csrf_token": token(c), **data}, files=files)


def stored_files(message: int) -> dict:
    return sql(
        "SELECT v.variants, v.files_first FROM message_versions v JOIN messages m "
        "ON m.current_version_id = v.id WHERE m.id = :m", m=message,
    ).one()  # fmt: skip


def test_message_editor_files():
    c = signed_in("admin")
    message = message_id(post(c, "/messages", page_id=demo.PAGE, key="T_FILES", name="Files"))
    upload = [("v.en.upload", ("steps.jpg", JPEG, "image/jpeg")),
              ("v.en.upload", ("voice.mp3", MP3, "audio/mpeg"))]  # fmt: skip
    form = editor_form(files_first="files")
    assert post_files(c, f"/messages/{message}", upload, **form).status_code == 303
    saved = stored_files(message)
    jpg, mp3 = saved.variants["en"]["files"]
    assert saved.files_first is True
    assert sql("SELECT kind FROM media_files WHERE id = :i", i=mp3).scalar() == "audio"

    # Shown to staff, with the right type and nosniff; nobody else gets it.
    got = c.get(f"/media/{jpg}")
    assert got.status_code == 200 and got.content == JPEG
    assert got.headers["content-type"] == "image/jpeg"
    assert got.headers["x-content-type-options"] == "nosniff"
    stranger = TestClient(app, base_url="https://testserver", follow_redirects=False)
    assert stranger.get(f"/media/{jpg}").status_code in (303, 401)
    assert c.get("/media/999999999").status_code == 404
    page = c.get(f"/messages/{message}").text
    assert f"/media/{jpg}" in page and "steps.jpg" in page and "Files before the text" in page
    assert f'name="v.en.files" value="{jpg}"' in c.get(f"/messages/{message}/edit").text
    assert f"/media/{mp3}" in c.get(f"/messages/{message}/preview").text

    # Reorder and remove, keep the text; the same files for every language.
    reorder = editor_form(**{
        "v.en.files": [str(jpg), str(mp3)], f"v.en.order.{jpg}": "2", f"v.en.order.{mp3}": "1",
        "v.si.text": "ආයුබෝවන්", "files_same": "on",
    })  # fmt: skip
    assert post(c, f"/messages/{message}", **reorder).status_code == 303
    saved = stored_files(message)
    assert saved.variants["en"]["files"] == [mp3, jpg] == saved.variants["si"]["files"]
    assert saved.files_first is False
    removed = editor_form(**{"v.en.files": [str(jpg), str(mp3)], f"v.en.remove.{jpg}": "on"})
    assert post(c, f"/messages/{message}", **removed).status_code == 303
    assert stored_files(message).variants["en"]["files"] == [mp3]

    # A file that is not a picture, video, or voice file is refused and nothing is saved.
    page_file = [("v.en.upload", ("evil.jpg", b"<html><script>", "image/jpeg"))]
    bad = post_files(c, f"/messages/{message}", page_file, **editor_form())
    assert bad.status_code == 400 and "not a JPEG" in bad.text
    assert stored_files(message).variants["en"]["files"] == [mp3]

    # Files only: no text needed.
    only = {**editor_form(**{"v.en.files": [str(mp3)]}), "v.en.text": "", "v.en.text_no_name": ""}
    only["t0.phrase"] = "files only please"
    assert post(c, f"/messages/{message}", **only).status_code == 303
    assert stored_files(message).variants["en"] == {"files": [mp3]}
    listing = c.get("/messages").text
    assert "T_FILES" in listing


def test_message_editor_round_trip():
    c = signed_in("admin")
    assert c.get("/messages/new").status_code == 200
    bad = post(c, "/messages", page_id=demo.PAGE, key="lower case", name="X")
    assert bad.status_code == 400 and "Please fix" in bad.text
    message = message_id(
        post(c, "/messages", page_id=demo.PAGE, key="T_SCREEN", name="Screen test")
    )
    assert c.get(f"/messages/{message}/edit").status_code == 200

    # A placeholder without a no-name version is refused, and what was typed stays.
    error = post(c, f"/messages/{message}", **editor_form(**{"v.en.text_no_name": ""}))
    assert error.status_code == 400 and "Please fix" in error.text
    assert "Hello {first_name}, see https://example.com/start" in error.text
    live = post(c, f"/messages/{message}/validate", **editor_form(**{"v.en.text_no_name": ""}))
    assert "Please fix" in live.text and "<html" not in live.text
    assert "No problems found" in post(c, f"/messages/{message}/validate", **editor_form()).text

    assert post(c, f"/messages/{message}", **editor_form()).status_code == 303
    assert post(c, f"/messages/{message}/enable").status_code == 303
    assert sql("SELECT status FROM messages WHERE id = :i", i=message).scalar() == "enabled"
    preview = c.get(f"/messages/{message}/preview").text
    assert "Hello Nimal, see https://example.com/start" in preview
    assert "Hello, see https://example.com/start" in preview

    changed = editor_form(**{
        "trigger_rows": "2", "t1.phrase": "screen two", "t1.window_min": "x",
        "b0.button_id": "T_SCR", "b0.target_key": "DEMO_LINK", "b0.label.en": "Link",
    })  # fmt: skip
    assert post(c, f"/messages/{message}", **changed).status_code == 400  # minutes: a number
    changed["t1.window_min"] = ""
    assert post(c, f"/messages/{message}", **changed).status_code == 303
    diff = c.get(f"/messages/{message}/versions/2").text
    assert "screen two" in diff and "diff-add" in diff
    assert c.get(f"/messages/{message}/versions/9").status_code == 404
    assert c.get(f"/messages/{message}/preview?version=9").status_code == 404
    assert c.get(f"/messages/{message}/preview?version=1").status_code == 200

    assert post(c, f"/messages/{message}/archive").status_code == 400  # still enabled
    assert post(c, f"/messages/{message}/disable").status_code == 303
    assert post(c, f"/messages/{message}/archive").status_code == 303
    assert sql("SELECT status FROM messages WHERE id = :i", i=message).scalar() == "archived"
    assert c.get("/messages/999999999").status_code == 404


def test_a_message_needs_a_saved_version_before_enabling():
    c = signed_in("admin")
    message = message_id(post(c, "/messages", page_id=demo.PAGE, key="T_EMPTY", name="Empty"))
    edit = c.get(f"/messages/{message}/edit")
    assert edit.status_code == 200 and 'name="v.si.text"' in edit.text
    response = post(c, f"/messages/{message}/enable")
    assert response.status_code == 400 and "save a version" in response.text


def test_a_huge_number_of_minutes_in_the_editor_is_a_message_not_a_crash():
    c = signed_in("admin")
    message = message_id(post(c, "/messages", page_id=demo.PAGE, key="T_WIN", name="Window"))
    form = editor_form(**{"t0.after_key": "DEMO_LINK", "t0.window_min": "9" * 5000})
    live = post(c, f"/messages/{message}/validate", **form)
    assert live.status_code == 200 and "a whole number of minutes, 1 to 100000" in live.text


def test_odd_row_counts_are_ignored():
    c = signed_in("admin")
    message = message_id(post(c, "/messages", page_id=demo.PAGE, key="T_ROWS", name="Rows"))
    form = editor_form(button_rows="many", trigger_rows="-3")
    assert post(c, f"/messages/{message}/validate", **form).status_code == 200


# --- Messages as a CSV file -----------------------------------------------------------------

WELCOME = "Hari {first_name}, app eka ona da?"


def welcome_version() -> int:
    return sql(
        "SELECT v.version FROM messages m JOIN message_versions v ON v.id = m.current_version_id "
        "WHERE m.key = 'DEMO_WELCOME'"
    ).scalar()


def upload(c: TestClient, path: str, raw: bytes, **extra):
    data = {"csrf_token": token(c), "page_id": demo.PAGE, **extra}  # a file is for one Page
    return c.post(path, data=data, files={"file": ("messages.csv", raw)})


def test_reps_and_admins_can_download_the_messages_as_a_csv_file():
    for role in ("rep", "admin"):
        c = signed_in(role)
        assert c.get("/messages/export.csv").status_code == 400  # two Pages: which one?
        response = c.get(f"/messages/export.csv?page_id={demo.PAGE}")
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/csv; charset=utf-8"
        assert re.fullmatch(
            r'attachment; filename="messages-demo-page-\d{4}-\d\d-\d\d\.csv"',
            response.headers["content-disposition"],
        )
        assert response.headers["cache-control"] == "no-store"
        assert response.content.startswith(b"\xef\xbb\xbfkey,name,status,")  # a BOM: Excel
        assert WELCOME in response.content.decode("utf-8-sig")
    audit = "SELECT count(*) FROM audit_log WHERE action = 'messages_export'"
    assert sql(audit).scalar() >= 2
    rep = signed_in("rep")
    assert "Export CSV" not in rep.get("/messages").text  # which Page? choose one first
    post(rep, "/page-filter", page_id=demo.PAGE)
    assert "Export CSV" in rep.get("/messages").text
    assert "Import CSV" not in signed_in("rep").get("/messages").text
    assert "/messages/import" in signed_in("admin").get("/messages").text


def test_only_admins_import():
    c = signed_in("rep")
    assert c.get("/messages/import").status_code == 403
    assert upload(c, "/messages/import", b"key\n").status_code == 403
    assert post(c, "/messages/import/apply", csv="key\n").status_code == 403
    assert "Check the file" in signed_in("admin").get("/messages/import").text


def test_import_checks_first_and_saves_only_when_asked():
    c = signed_in("admin")
    file_text = c.get(f"/messages/export.csv?page_id={demo.PAGE}").content.decode("utf-8-sig")
    assert WELCOME in file_text
    edited = file_text.replace(WELCOME, WELCOME + " (edited)")
    before = welcome_version()
    versions_before = sql("SELECT count(*) FROM message_versions").scalar()

    checked = upload(c, "/messages/import", edited.encode("utf-8-sig"))
    assert checked.status_code == 200
    assert "Nothing is saved yet" in checked.text and "Save these changes" in checked.text
    assert "DEMO_WELCOME" in checked.text and "si-Latn text" in checked.text
    assert welcome_version() == before  # a check saves nothing
    audit = "SELECT count(*) FROM audit_log WHERE action = 'messages_import'"
    assert sql(audit).scalar() == 0

    # The check page carries the file in a hidden field; a browser sends its line breaks as CRLF.
    hidden = re.search(r'<textarea name="csv" hidden>(.*?)</textarea>', checked.text, re.S)
    carried = html.unescape(hidden.group(1)).replace("\n", "\r\n")
    saved = post(c, "/messages/import/apply", csv=carried, page_id=demo.PAGE)
    assert saved.status_code == 200 and "Done." in saved.text and "1 changed" in saved.text
    assert welcome_version() == before + 1
    assert sql("SELECT count(*) FROM message_versions").scalar() == versions_before + 1
    assert sql(audit).scalar() == 1
    status = sql("SELECT status FROM messages WHERE key = 'DEMO_WELCOME'").scalar()
    assert status == "enabled"  # an import never changes the status

    again = upload(c, "/messages/import", edited.encode())
    assert "changes nothing" in again.text and "Save these changes" not in again.text
    nothing = post(c, "/messages/import/apply", csv=edited, page_id=demo.PAGE)  # no change
    assert "0 new and 0 changed" in nothing.text and sql(audit).scalar() == 1


def test_import_shows_every_problem_and_saves_nothing():
    c = signed_in("admin")
    before = welcome_version()
    bad_header = upload(c, "/messages/import", b"key,descripton\nDEMO_WELCOME,x\n")
    assert bad_header.status_code == 400 and "Nothing was imported" in bad_header.text
    assert "unknown columns: descripton" in bad_header.text
    not_text = upload(c, "/messages/import", b"key\n\xff\xfe\xfa")
    assert not_text.status_code == 400 and "CSV UTF-8" in not_text.text
    no_file = post(c, "/messages/import", page_id=demo.PAGE)
    assert no_file.status_code == 400 and "column names" in no_file.text
    bad_cell = upload(c, "/messages/import", b"key,en_text\nDEMO_WELCOME,\nNEW_ONE,x\n")
    assert "row 3 (NEW_ONE): name: 1-100 characters" in bad_cell.text
    assert "Save these changes" not in bad_cell.text
    broken_apply = post(
        c, "/messages/import/apply", csv="key,model_may_choose\nDEMO_LINK,maybe\n",
        page_id=demo.PAGE,
    )  # fmt: skip
    no_page = post(c, "/messages/import/apply", csv="key\nDEMO_LINK\n", page_id="nowhere")
    assert no_page.status_code == 400 and "Choose a connected Page" in no_page.text
    assert broken_apply.status_code == 400 and "write yes or no" in broken_apply.text
    assert welcome_version() == before
    forged = c.post(
        "/messages/import", data={"csrf_token": "wrong"}, files={"file": ("m.csv", b"key\n")}
    )
    assert forged.status_code == 403


# --- Spend ---------------------------------------------------------------------------------


def period_cap(page_id: str = demo.PAGE) -> int:
    return sql(
        "SELECT cap_micro FROM budget_periods WHERE period_start <= now() AND period_end > now() "
        "AND page_id = :p",
        p=page_id,
    ).scalar()


def test_spend_page_for_reps_shows_values_but_no_controls():
    c = signed_in("rep")
    page = c.get("/spend").text
    for words in ("Recorded, confirmed", "$0.000420", "$0.000310", "Pending", "$0.002175",
                  "demo/model", "includes estimates", "Running"):  # fmt: skip
        assert words in page, words
    assert "Set cap" not in page and "Pause every Page" not in page
    assert "Demo Page" in page and "Every Page and the shared AI key" in page
    assert "AI cost per day" in page and 'class="bar series-1"' in page  # demo calls cost
    assert post(c, "/spend/cap", cap_usd="1", page_id=demo.PAGE).status_code == 403


def test_cap_pause_resume_and_blockers():
    c = signed_in("admin")
    other = period_cap(flow.PAGE)
    assert post(c, "/spend/cap", cap_usd="$12.50", page_id=demo.PAGE).status_code == 303
    assert period_cap() == 12_500_000
    assert period_cap(flow.PAGE) == other  # each Page has its own cap (BUD-08)
    bad = post(c, "/spend/cap", cap_usd="lots", page_id=demo.PAGE)
    assert bad.status_code == 400 and "US dollars" in bad.text
    no_page = post(c, "/spend/cap", cap_usd="1")
    assert no_page.status_code == 400 and "connected Page" in no_page.text
    assert post(c, "/automation/pause", page_id=demo.PAGE).status_code == 303
    assert "Paused by staff" in c.get("/spend").text
    assert post(c, "/automation/resume", page_id=demo.PAGE).status_code == 303
    assert post(c, "/automation/pause").status_code == 303  # every Page
    paused = "SELECT page_id FROM automation_blockers WHERE kind = 'MANUAL_PAUSE' AND " \
             "resolved_at IS NULL"  # fmt: skip
    assert sql(paused).scalars().all() == [None]
    assert post(c, "/automation/resume").status_code == 303
    sql("INSERT INTO automation_blockers (kind, details, page_id) VALUES ('META_AUTH', 'test', :p)",
        p=demo.PAGE)  # fmt: skip
    blocker = sql(
        "SELECT id FROM automation_blockers WHERE kind = 'META_AUTH' AND resolved_at IS NULL"
    ).scalar()
    assert "Blocked by an operational issue" in c.get("/spend").text
    assert post(c, f"/blockers/{blocker}/resolve").status_code == 303
    assert sql("SELECT resolved_at FROM automation_blockers WHERE id = :i", i=blocker).scalar()
    # Above recorded spend, but not above spend plus the open reservation: full, not latched.
    assert post(c, "/spend/cap", cap_usd="0.002", page_id=demo.PAGE).status_code == 303
    assert "Paused for budget" in c.get("/spend").text and "% of this Page" in c.get("/spend").text
    post(c, "/automation/pause", page_id=demo.PAGE)
    refused = post(c, "/automation/resume", page_id=demo.PAGE)
    assert refused.status_code == 400 and "No budget left" in refused.text


def test_record_the_gateway_total_and_release_a_call():
    c = signed_in("admin")
    uncertain = sql(
        "SELECT id FROM model_attempts WHERE model = 'demo/model' AND state = 'uncertain'"
    ).scalar()
    form = {"csrf_token": token(c), "gateway_usd": "0.001", "release": str(uncertain),
            "note": "weekly"}  # fmt: skip
    assert c.post("/spend/reconcile", data=form).status_code == 303
    assert sql("SELECT state FROM model_attempts WHERE id = :i", i=uncertain).scalar() == "released"
    assert "weekly" in c.get("/spend").text
    assert post(c, "/spend/reconcile", gateway_usd="-1").status_code == 400
    assert post(c, "/spend/reconcile", gateway_usd="1", note="x" * 501).status_code == 400


# --- Settings ------------------------------------------------------------------------------


def setting(key: str):
    return sql("SELECT value FROM settings WHERE key = :k", k=key).scalar()


def test_alert_timing_settings():
    c = signed_in("admin")
    page = c.get("/settings").text
    assert "Alert timing" in page and 'name="webhook_silent_minutes"' in page
    assert (
        'href="#alerts"' in page
        and 'name="alert_repeat_minutes" inputmode="numeric" value="30"' in page
    )
    saved = post(c, "/settings/alerts", webhook_silent_minutes="45", alert_repeat_minutes="15")
    assert saved.status_code == 303
    assert (setting("webhook_silent_minutes"), setting("alert_repeat_minutes")) == (45, 15)
    assert 'name="webhook_silent_minutes" inputmode="numeric" value="45"' in c.get("/settings").text
    for bad in ("4", "1441", "often", ""):
        refused = post(c, "/settings/alerts", webhook_silent_minutes=bad, alert_repeat_minutes="15")
        assert refused.status_code == 400 and "a whole number from 5 to 1440" in refused.text
    assert setting("webhook_silent_minutes") == 45
    assert (
        post(signed_in("rep"), "/settings/alerts", webhook_silent_minutes="45").status_code == 403
    )


def test_settings_are_for_admins_only():
    c = signed_in("rep")
    assert c.get("/settings").status_code == 403
    assert post(c, "/settings/review", mode="sample", percent="5").status_code == 403


def test_settings_page_terms_and_domains():
    c = signed_in("admin")
    page = c.get("/settings").text
    for words in ("Sensitive terms", "example.com", "HUMAN_NEEDED", "Page labels", "Thresholds"):
        assert words in page, words
    added = post(c, "/settings/terms", term="ZZ Screen  Term", topic="payment", language="en")
    assert added.status_code == 303
    term = sql("SELECT id FROM sensitive_terms WHERE normalized_term = 'zz screen term'").scalar()
    assert term
    assert post(c, "/settings/terms", term=" ", topic="payment").status_code == 400
    assert post(c, "/settings/terms", term="zz screen x", topic="nope").status_code == 400
    bad_language = post(c, "/settings/terms", term="zz screen x", topic="payment", language="fr")
    assert bad_language.status_code == 400
    assert post(c, f"/settings/terms/{term}/delete").status_code == 303
    assert not sql("SELECT 1 FROM sensitive_terms WHERE id = :i", i=term).scalar()
    assert post(c, "/settings/domains", domain="Screens.Example").status_code == 303
    assert post(c, "/settings/domains", domain="not a domain").status_code == 400
    assert post(c, "/settings/domains/delete", domain="screens.example").status_code == 303
    in_use = post(c, "/settings/domains/delete", domain="example.com")
    assert in_use.status_code == 400 and "still links" in in_use.text


def test_review_mode_thresholds_start_and_hours():
    c = signed_in("admin")
    sampled = post(c, "/settings/review", mode="sample", percent="30", next="/spend")
    assert sampled.headers["location"] == "/spend"
    assert (setting("review_mode"), setting("review_sample_percent")) == ("sample", 30)
    assert post(c, "/settings/review", mode="sample", percent="0").status_code == 400
    assert post(c, "/settings/review", mode="some").status_code == 400
    numbers = {"reply_deadline_seconds": "240", "debounce_ms": "1000",
               "near_cap_warning_percent": "75", "model_context_turns": "3",
               "model_max_input_tokens": "1200", "model_max_output_tokens": "50"}  # fmt: skip
    saved = post(c, "/settings/thresholds", model_suitability_min="medium", **numbers)
    assert saved.status_code == 303
    assert (setting("model_suitability_min"), setting("debounce_ms")) == ("medium", 1000)
    too_big = {**numbers, "debounce_ms": "99999"}
    assert (
        post(c, "/settings/thresholds", model_suitability_min="medium", **too_big).status_code
        == 400
    )
    assert (
        post(c, "/settings/thresholds", model_suitability_min="best", **numbers).status_code == 400
    )
    assert post(c, "/settings/hours", start="09:00", end="22:30").status_code == 303
    assert setting("active_hours") == {"start": "09:00", "end": "22:30", "tz": "Asia/Colombo"}
    assert post(c, "/settings/hours", start="9am", end="22:30").status_code == 400
    changes = sql("SELECT count(*) FROM audit_log WHERE action = 'setting_change'").scalar()
    assert changes >= 10


# --- Pages and languages (design §26.7) ----------------------------------------------------


def page_row(page_id: str = demo.PAGE):
    return sql("SELECT * FROM pages WHERE id = :p", p=page_id).one()


def test_pages_screen_for_reps_and_admins():
    rep = signed_in("rep")
    page = rep.get("/pages").text
    for words in ("Demo Page", "demo-page", "Sinhala", "Singlish", "English", "Languages"):
        assert words in page, words
    assert "Connect a Page" not in page and "Add a language" not in page
    assert "Name for staff" not in rep.get(f"/pages/{demo.PAGE}").text
    assert post(rep, "/pages", token="x").status_code == 403
    assert post(rep, "/languages", code="ta", name="Tamil", menu_label="T").status_code == 403
    assert post(rep, f"/pages/{demo.PAGE}/pause").status_code == 403
    admin = signed_in("admin").get("/pages").text
    assert "Connect a Page" in admin and "Add a language" in admin
    assert signed_in("admin").get("/pages/nowhere").status_code == 404


def test_a_page_s_languages_ai_switch_and_start_message():
    c = signed_in("admin")
    url = f"/pages/{demo.PAGE}"
    form = {"csrf_token": token(c), "name": "Demo LK", "languages": ["si", "en"],
            "model_languages": ["en"], "human_label": "Talk to us",
            "start_message_key": "DEMO_WELCOME"}  # fmt: skip
    saved = c.post(url, data=form)
    assert saved.status_code == 200 and "Saved" in saved.text
    row = page_row()
    assert (row.name, row.languages, row.model_languages) == ("Demo LK", ["si", "en"], ["en"])
    assert (row.menu_human_label, row.start_message_key) == ("Talk to us", "DEMO_WELCOME")
    for bad, words in (
        ({"model_languages": ["si-Latn"]}, "only be on for the Page"),
        ({"start_message_key": "NOPE"}, "not an enabled message of this Page"),
        ({"languages": []}, "at least one language"),
        ({"languages": ["xx"]}, "Unknown languages"),
        ({"human_label": ""}, "Talk to a person"),
    ):
        refused = c.post(url, data={**form, **bad})
        assert refused.status_code == 400 and words in refused.text, words
    assert page_row().name == "Demo LK"  # nothing changed


def test_the_language_detector_choice(monkeypatch):
    c = signed_in("admin")
    url = f"/pages/{demo.PAGE}"
    page = c.get(url).text
    assert "Language detection" in page and "AI when the word lists are unsure" in page
    assert "never tested" in page
    row = page_row()
    form = {"csrf_token": token(c), "name": row.name, "languages": list(row.languages),
            "model_languages": list(row.model_languages), "human_label": row.menu_human_label,
            "start_message_key": row.start_message_key or "",
            "language_detector": "ai_unsure"}  # fmt: skip
    monkeypatch.setattr(get_settings(), "detect_model", "")
    refused = c.post(url, data=form)
    assert refused.status_code == 400 and "needs a detection model" in refused.text
    monkeypatch.setattr(get_settings(), "detect_model", "test-detect")
    monkeypatch.setattr(get_settings(), "detect_price_version", "test-det-v1")
    refused = c.post(url, data=form)
    assert refused.status_code == 400 and "needs a price" in refused.text
    sql("INSERT INTO model_prices VALUES ('test-det-v1', 'test-detect', 100000, 400000, now())")
    assert c.post(url, data=form).status_code == 200
    assert page_row().language_detector == "ai_unsure"
    assert c.post(url, data={**form, "language_detector": "magic"}).status_code == 400
    del form["language_detector"]  # an older form keeps the current choice
    assert c.post(url, data=form).status_code == 200
    assert page_row().language_detector == "ai_unsure"
    assert "AI when the word lists are unsure" in signed_in("rep").get(url).text


def test_the_default_language_choice():
    c = signed_in("admin")
    url = f"/pages/{demo.PAGE}"
    assert "Default language" in c.get(url).text
    row = page_row()
    form = {"csrf_token": token(c), "name": row.name, "languages": list(row.languages),
            "model_languages": list(row.model_languages), "human_label": row.menu_human_label,
            "start_message_key": row.start_message_key or "", "default_language": "en"}  # fmt: skip
    try:
        assert c.post(url, data=form).status_code == 200
        assert page_row().default_language == "en"
        refused = c.post(url, data={**form, "default_language": "xx"})
        assert refused.status_code == 400 and "default language" in refused.text
    finally:
        assert c.post(url, data={**form, "default_language": ""}).status_code == 200
    assert page_row().default_language is None


def test_a_language_found_by_the_ai_shows_on_the_review_and_conversation_screens():
    sql("UPDATE decisions SET language_reason = 'ai' WHERE conversation_id = :c",
        c=demo_conv("demo-1"))  # fmt: skip
    c = signed_in("rep")
    assert "language found by the AI" in c.get("/reviews").text
    assert "found by the AI" in c.get(f"/conversations/{demo_conv('demo-1')}").text


def test_ice_breakers_pause_resume_and_setup(monkeypatch):
    c = signed_in("admin")
    url = f"/pages/{demo.PAGE}"
    form = {"ib0.question": "How do I get the app?", "ib0.payload": "BTN:DEMO_YES"}
    assert post(c, f"{url}/ice-breakers", **form).status_code == 200
    assert page_row().ice_breakers == [{"question": "How do I get the app?",
                                        "payload": "BTN:DEMO_YES"}]  # fmt: skip
    bad = post(c, f"{url}/ice-breakers", **{**form, "ib0.payload": "anything"})
    assert bad.status_code == 400 and "payload" in bad.text
    assert "Paused" in post(c, f"{url}/pause").text
    blocker = "SELECT count(*) FROM automation_blockers WHERE kind = 'MANUAL_PAUSE' " \
              "AND page_id = :p AND resolved_at IS NULL"  # fmt: skip
    assert sql(blocker, p=demo.PAGE).scalar() == 1
    assert "Resumed" in post(c, f"{url}/resume").text
    assert sql(blocker, p=demo.PAGE).scalar() == 0
    monkeypatch.setattr(pages_ui, "setup_page", lambda page_id: [])
    assert "Labels and the menu are set up" in post(c, f"{url}/setup").text
    monkeypatch.setattr(pages_ui, "setup_page", lambda page_id: ["Labels were not set up: x"])
    failed = post(c, f"{url}/setup")
    assert failed.status_code == 400 and "Labels were not set up" in failed.text


def test_connect_replace_token_and_remove_a_page(fake_meta, monkeypatch):
    monkeypatch.setattr(get_settings(), "graph_base_url", fake_meta.url)
    fake_meta.configure(tokens={"tok-new": {"id": "777000", "name": "Shop IN"},
                                "tok-two": {"id": "777000", "name": "Shop IN"},
                                "tok-demo": {"id": demo.PAGE, "name": "Demo"}})  # fmt: skip
    c = signed_in("admin")
    wrong = post(c, "/pages", token="tok-unknown")
    assert wrong.status_code == 400 and "did not accept" in wrong.text
    again = post(c, "/pages", token="tok-demo")
    assert again.status_code == 400 and "already connected" in again.text
    added = post(c, "/pages", token="tok-new")
    assert added.status_code == 200 and "The Page is connected" in added.text
    row = page_row("777000")
    assert (row.name, row.status, row.languages) == ("Shop IN", "active", ["si", "si-Latn", "en"])
    assert b"tok-new" not in bytes(row.token_encrypted)  # stored locked
    assert "tok-new" not in c.get("/pages/777000").text  # never shown again
    assert "777000" in fake_meta.state()["subscribed"]
    no_cap = sql("SELECT count(*) FROM automation_blockers WHERE kind = 'NO_CAP' "
                 "AND page_id = '777000' AND resolved_at IS NULL").scalar()  # fmt: skip
    assert no_cap == 1  # quiet until an admin sets a cap
    other = post(c, "/pages/777000/token", token="tok-demo")
    assert other.status_code == 400 and "another Page" in other.text
    assert "The new token is saved" in post(c, "/pages/777000/token", token="tok-two").text
    not_confirmed = post(c, "/pages/777000/remove", confirm="nope")
    assert not_confirmed.status_code == 400 and "Type the Page ID" in not_confirmed.text
    assert post(c, "/pages/777000/remove", confirm="777000").status_code == 303
    row = page_row("777000")
    assert (row.status, row.token_encrypted) == ("removed", None)
    assert "777000" not in fake_meta.state()["subscribed"]


def test_add_and_change_a_language():
    c = signed_in("admin")
    added = post(c, "/languages", code="ta", name="Tamil", menu_label="தமிழ்", script="Taml")
    assert added.status_code == 200 and "Language added" in added.text
    row = sql("SELECT * FROM languages WHERE code = 'ta'").one()
    assert (row.name, row.menu_label, row.script, row.builtin) == ("Tamil", "தமிழ்", "Taml", False)
    for bad, words in (
        ({"code": "ta"}, "already in the list"),
        ({"code": "Tamil"}, "short language code"),
        ({"code": "hi", "script": "Klingon"}, "Alphabet"),
        ({"code": "hi", "menu_label": ""}, "Menu label"),
    ):
        refused = post(c, "/languages", **{"name": "X", "menu_label": "X", **bad})
        assert refused.status_code == 400 and words in refused.text, words
    assert post(c, "/languages/ta", name="Tamil", menu_label="Tamil", script="").status_code == 200
    assert sql("SELECT script FROM languages WHERE code = 'ta'").scalar() is None
    fixed = post(c, "/languages/si", name="Sinhala", menu_label="සිංහල", script="")
    assert fixed.status_code == 400 and "built-in" in fixed.text
    # Two languages with the same alphabet cannot share a Page.
    post(c, "/languages", code="ta", name="Tamil", menu_label="T")  # already there: refused
    post(c, "/languages/ta", name="Tamil", menu_label="T", script="Sinh")
    form = {"csrf_token": token(c), "name": "Demo", "languages": ["si", "ta"],
            "human_label": "Talk"}  # fmt: skip
    same = c.post(f"/pages/{demo.PAGE}", data=form)
    assert same.status_code == 400 and "same alphabet" in same.text


def test_the_page_switcher_filters_the_lists():
    c = signed_in("admin")
    page = c.get("/queue").text
    assert 'action="/page-filter"' in page and "All Pages" in page
    chosen = post(c, "/page-filter", page_id=flow.PAGE, next="/conversations")
    assert chosen.status_code == 303 and chosen.headers["location"] == "/conversations"
    assert "Kamal" not in c.get("/conversations").text  # the demo chats are on the other Page
    post(c, "/page-filter", page_id=demo.PAGE, next="/")
    assert "Kamal" in c.get("/conversations").text
    post(c, "/page-filter", page_id="", next="/")
    assert "Kamal" in c.get("/conversations").text
    outside = post(c, "/page-filter", page_id="", next="https://evil.example/")
    assert outside.headers["location"] == "/"


# --- Demo tool -----------------------------------------------------------------------------


def test_demo_tool_refuses_outside_dev(capsys):
    assert demo.main(["clear"]) == 1
    assert "development only" in capsys.readouterr().err


def test_demo_tool_in_dev(monkeypatch, capsys):
    monkeypatch.setattr(get_settings(), "app_env", "dev")
    assert demo.main(["seed", "--user", "admin@screens.test"]) == 1  # already seeded
    assert "already exists" in capsys.readouterr().err
    assert demo.main(["seed", "--user", "nobody@screens.test"]) == 1
    assert demo.main(["clear"]) == 0
    assert "Removed 5 demo conversations." in capsys.readouterr().out
    assert demo.main(["seed", "--user", "admin@screens.test"]) == 0
    assert "Seeded 2 messages and 5 conversations." in capsys.readouterr().out
    count = sql("SELECT count(*) FROM conversations WHERE page_id = 'demo-page'").scalar()
    assert count == 5


def test_edge_paths_across_screens(monkeypatch):
    """Repeats and no-ops: nothing breaks and nothing is recorded twice."""
    from app.dashboard import conversations

    c = signed_in("admin")
    assert "Kamal" in c.get("/conversations").text  # no search: most recent first
    conv = demo_conv("demo-1")
    sql(
        "INSERT INTO events (page_id, source_key, conversation_id, kind, direction, meta_ts, text)"
        " VALUES ('demo-page', 'demo-echo', :c, 'echo_bot', 'out', now(), 'BOT ECHO TEXT')",
        c=conv,
    )
    assert "BOT ECHO TEXT" not in c.get(f"/conversations/{conv}").text  # shown as the reply
    assert "Returned to bot" in c.get(f"/conversations/{demo_conv('demo-5')}").text

    path = f"/conversations/{conv}/milestones"
    post(c, path, kind="APP_DOWNLOADED", evidence="first")
    post(c, path, kind="APP_DOWNLOADED", evidence="second")
    rows = sql("SELECT evidence FROM milestones WHERE conversation_id = :c "
               "AND kind = 'APP_DOWNLOADED'", c=conv).scalars().all()  # fmt: skip
    assert rows == ["first"]  # once per contact
    monkeypatch.setattr(conversations, "create_job", lambda *args: None)  # already queued
    assert post(c, f"/conversations/{conv}/refresh-name").status_code == 303

    sql("UPDATE conversations SET last_inbound_at = NULL WHERE id = :c", c=demo_conv("demo-2"))
    assert "Unknown" in c.get("/queue").text
    resolved = handoff_of("demo-5")
    assert post(c, f"/handoffs/{resolved}/claim").status_code == 409  # not open
    assert sql("SELECT status FROM handoffs WHERE id = :i", i=resolved).scalar() == "resolved"

    sql("INSERT INTO contact_labels (conversation_id, label_key, desired, desired_seq, "
        "sync_status) VALUES (:c, 'HUMAN_NEEDED', true, 1, 'pending')", c=conv)  # fmt: skip
    assert "pending 1" in c.get("/settings").text
    assert post(c, "/settings/terms/999999999/delete").status_code == 303
    assert post(c, "/settings/review", mode="all").status_code == 303
    assert setting("review_mode") == "all"
    assert post(c, "/blockers/999999999/resolve").status_code == 303


def test_review_fixes(monkeypatch):
    """Code review fixes: forced name refresh, no silent takeover, stale clicks, domains,
    overdue jobs only, odd digits, and review context."""
    from app.dashboard import overview

    admin, rep = signed_in("admin"), signed_in("rep")
    conv = demo_conv("demo-3")
    sql("UPDATE conversations SET first_name_at = now() - interval '2 days' WHERE id = :c", c=conv)
    post(rep, f"/conversations/{conv}/refresh-name")
    assert sql("SELECT first_name_at FROM conversations WHERE id = :c", c=conv).scalar() is None

    claimed = handoff_of("demo-4")  # the admin's case
    assert post(rep, f"/handoffs/{claimed}/claim").status_code == 409
    assert "Ruwan" in rep.get("/queue").text
    row = re.search(r"Ruwan.*?</tr>", rep.get("/queue").text, re.S).group(0)
    assert f"/handoffs/{claimed}/claim" not in row  # no Claim button on someone else's case
    post(admin, f"/handoffs/{claimed}/resolve")
    stale = post(rep, f"/handoffs/{claimed}/return")
    assert stale.status_code == 409 and "Reload" in stale.text

    post(admin, "/settings/domains", domain="app.example.com")
    sql("UPDATE message_versions SET links = ARRAY['https://app.example.com/x'] WHERE id = "
        "(SELECT current_version_id FROM messages WHERE key = 'DEMO_LINK')")  # fmt: skip
    assert post(admin, "/settings/domains/delete", domain=" Example.COM ").status_code == 303
    gone = sql("SELECT count(*) FROM allowed_link_domains WHERE domain = 'example.com'").scalar()
    assert gone == 0  # app.example.com still covers the link
    refused = post(admin, "/settings/domains/delete", domain="app.example.com")
    assert refused.status_code == 400 and "app.example.com" in refused.text
    sql("UPDATE message_versions SET links = ARRAY['www.app.example.com/x'] WHERE id = "
        "(SELECT current_version_id FROM messages WHERE key = 'DEMO_LINK')")  # fmt: skip
    bare = post(admin, "/settings/domains/delete", domain="app.example.com")
    assert bare.status_code == 400 and "www.app.example.com" in bare.text  # written without https
    before = sql("SELECT count(*) FROM audit_log WHERE action = 'domain_delete'").scalar()
    post(admin, "/settings/domains/delete", domain="never.example")
    assert sql("SELECT count(*) FROM audit_log WHERE action = 'domain_delete'").scalar() == before
    sql("INSERT INTO allowed_link_domains VALUES ('example.com') ON CONFLICT DO NOTHING")

    sql("INSERT INTO jobs (kind, queue, idempotency_key, due_at) "
        "VALUES ('decide', 'inbound', 'screens-future', now() + interval '1 hour')")  # fmt: skip
    try:
        with transaction() as session:
            assert overview.health(session)["oldest_job"] is None  # not due yet
    finally:
        sql("DELETE FROM jobs WHERE idempotency_key = 'screens-future'")

    numbers = {"reply_deadline_seconds": "²", "debounce_ms": "1000",
               "near_cap_warning_percent": "75", "model_context_turns": "3",
               "model_max_input_tokens": "1200", "model_max_output_tokens": "50"}  # fmt: skip
    assert post(admin, "/settings/thresholds", model_suitability_min="high",
                **numbers).status_code == 400  # fmt: skip
    message = message_id(post(admin, "/messages", page_id=demo.PAGE, key="T_DIGITS", name="Digits"))
    odd = post(admin, f"/messages/{message}", **editor_form(**{"t0.window_min": "²"}))
    assert odd.status_code == 400

    first = demo_conv("demo-1")
    sql("INSERT INTO events (page_id, source_key, conversation_id, kind, direction, meta_ts, "
        "text, actionable) VALUES ('demo-page', 'demo-earlier', :c, 'text', 'in', "
        "now() - interval '3 days', 'AN EARLIER QUESTION', true)", c=first)  # fmt: skip
    assert "AN EARLIER QUESTION" in rep.get("/reviews").text
