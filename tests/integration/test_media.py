"""Files in messages through the fake Meta Graph API (plan S25, design §27, T20).

Each test drives the real flow: signed webhook, decide job, send job. Meta is the fake,
which also answers the Attachment Upload API.
"""

import pytest

from app.db.session import transaction
from app.jobs import tasks
from app.messages import media, versions
from app.meta import errors
from app.meta import graph as meta_graph
from app.meta.tokens import TokenKeyError
from app.sending import dispatch, media_upload, reconcile
from app.tools import messages as yaml_tool
from tests.support import flow
from tests.support import webhook as wh
from tests.support.flow import conv, decisions, open_handoff_reasons, outbound, post, run_jobs, sql

JPEG = b"\xff\xd8\xff\xe0" + b"j" * 40
MP4 = b"\x00\x00\x00\x18ftypisom" + b"v" * 40
MP3 = b"ID3\x04" + b"a" * 40


@pytest.fixture(autouse=True)
def flow_db(monkeypatch):
    monkeypatch.setattr(tasks, "publish", lambda *args: True)
    with flow.cleaned():
        yield


@pytest.fixture
def meta(fake_meta, monkeypatch):
    client = meta_graph.Graph(fake_meta.url, "v23.0", "test-page-token", flow.PAGE)
    monkeypatch.setattr(meta_graph, "graph", lambda page_id: client)
    return fake_meta


def stored(name: str, data: bytes) -> int:
    with transaction() as session:
        return media.store(session, name, data, flow.flow_user()).id


@pytest.fixture
def files():
    return {"jpg": stored("steps.jpg", JPEG), "mp4": stored("how.mp4", MP4),
            "mp3": stored("voice.mp3", MP3)}  # fmt: skip


def catalog_with(variant: dict, files_first: bool = False, buttons: bool = True) -> dict:
    spec = {
        "variants": {"en": variant},
        "triggers": [{"phrase": "show me"}],
        "files_first": files_first,
        "buttons": [{"button_id": "T_NEXT", "labels": {"en": "Next"}, "target_key": "T_PLAIN"}]
        if buttons
        else [],
    }
    return flow.make_catalog({"T_FILES": spec, "T_PLAIN": {"variants": {"en": {"text": "Plain"}}}})


def sends(meta):
    return [c["body"]["message"] for c in meta.calls("/me/messages")]


def uploads(meta):
    return meta.state()["uploads"]


def say(text="show me", psid="u1"):
    post(wh.text(psid, text))
    run_jobs("decide", "send")


def kind(message: dict) -> str:
    return "text" if "text" in message else message["attachment"]["type"]


# --- success ---------------------------------------------------------------------------------


def test_text_then_files_in_order_with_buttons_on_the_last(meta, files):
    catalog_with({"text": "Watch this", "files": [files["jpg"], files["mp4"], files["mp3"]]})
    say()
    sent = sends(meta)
    o = outbound()
    assert [kind(m) for m in sent] == ["text", "image", "video", "audio"]
    assert [m["metadata"] for m in sent] == [f"ob:{o.id}:{n}" for n in range(4)]
    assert ["quick_replies" in m for m in sent] == [False, False, False, True]
    assert sent[0]["text"] == "Watch this"
    ups = uploads(meta)
    assert [u["content_type"] for u in ups] == ["image/jpeg", "video/mp4", "audio/mpeg"]
    assert sent[1]["attachment"]["payload"] == {"attachment_id": ups[0]["attachment_id"]}
    assert (o.status, o.parts_sent, len(o.part_mids)) == ("sent", 4, 4)
    assert o.meta_mid == o.part_mids[0]
    assert [p["type"] for p in o.parts] == ["text", "file", "file", "file"]
    assert all("attachment_id" not in p for p in o.parts)  # Meta's ids are not kept per reply
    assert sql("SELECT count(*) FROM review_items WHERE outbound_id = :o", o=o.id).scalar() == 1
    assert decisions()[-1].status == "sent"
    assert conv().ownership == "bot"
    assert sql("SELECT count(*) FROM jobs WHERE kind = 'tg_read'").scalar() == 0  # Meta: none


def test_a_second_reply_reuses_the_saved_copies(meta, files):
    catalog_with({"text": "Watch", "files": [files["jpg"]]})
    say()
    say(psid="u2")
    assert len(uploads(meta)) == 1
    assert len(sends(meta)) == 4


def test_files_first(meta, files):
    catalog_with({"text": "Below", "files": [files["jpg"]]}, files_first=True)
    say()
    assert [kind(m) for m in sends(meta)] == ["image", "text"]


def test_a_files_only_variant_sends(meta, files):
    catalog_with({"files": [files["mp3"]]}, buttons=False)
    say()
    [only] = sends(meta)
    assert kind(only) == "audio" and "quick_replies" not in only
    assert (outbound().status, outbound().rendered_text) == ("sent", "")


def test_an_old_saved_copy_is_uploaded_again(meta, files):
    catalog_with({"text": "Watch", "files": [files["jpg"]]})
    say()
    sql("UPDATE page_media SET uploaded_at = now() - interval '81 days'")
    say(psid="u2")
    assert len(uploads(meta)) == 2
    first, second = (u["attachment_id"] for u in uploads(meta))
    assert sends(meta)[-1]["attachment"]["payload"]["attachment_id"] == second != first


def test_enabling_a_message_warms_its_uploads(meta, files):
    catalog_with({"text": "Watch", "files": [files["jpg"], files["mp4"]]})
    assert sql("SELECT count(*) FROM jobs WHERE kind = 'media_upload'").scalar() == 1
    for job_id in sql("SELECT id FROM jobs WHERE kind = 'media_upload'").scalars():
        tasks.run_job(job_id)  # a Page job, with no conversation
    assert len(uploads(meta)) == 2
    say()
    assert len(uploads(meta)) == 2  # the reply did not wait for an upload


# --- failures ----------------------------------------------------------------------------------


def test_a_later_bubble_rejected_stops_the_rest_and_hands_off(meta, files):
    catalog_with({"text": "Watch", "files": [files["jpg"], files["mp4"]]})
    meta.script({"path": "/me/messages"}, {"path": "/me/messages", "code": 100})
    say()
    assert [kind(m) for m in sends(meta)] == ["text", "image"]  # the video is never sent
    o = outbound()
    assert (o.status, o.parts_sent) == ("sent", 1)
    assert o.error_detail.startswith("partial 1/3")
    assert "SEND_FAILED" in open_handoff_reasons()
    assert conv().ownership == "human"
    assert decisions()[-1].status == "sent"  # the customer got part of it
    assert sql("SELECT count(*) FROM review_items WHERE outbound_id = :o", o=o.id).scalar() == 1


def test_an_unknown_later_bubble_stops_the_rest(meta, files):
    catalog_with({"text": "Watch", "files": [files["jpg"], files["mp4"]]})
    meta.script({"path": "/me/messages"}, {"path": "/me/messages", "status": 500})
    say()
    assert len(sends(meta)) == 2
    assert "SEND_UNCERTAIN" in open_handoff_reasons()


def test_a_refused_saved_copy_is_uploaded_again_once(meta, files):
    catalog_with({"files": [files["jpg"]]}, buttons=False)
    # Meta's real answer to a stale attachment id (seen on the test Page, S25.1).
    meta.script({"path": "/me/messages", "code": -1, "subcode": 2018012})
    say()
    assert len(uploads(meta)) == 2  # the refused copy was forgotten and uploaded again
    assert len(sends(meta)) == 2
    assert outbound().status == "sent"


def test_a_failing_upload_retries_then_goes_to_staff(meta, files):
    catalog_with({"text": "Watch", "files": [files["jpg"]]})
    meta.script(*[{"path": "/message_attachments", "status": 500}] * 3)
    say()
    assert sends(meta) == []  # nothing is sent without every file
    assert "SEND_FAILED" in open_handoff_reasons()
    assert outbound().error_code == "http_500"


def test_a_crash_between_bubbles_never_resends(meta, files, monkeypatch):
    catalog_with({"text": "Watch", "files": [files["jpg"], files["mp4"]]})
    real = dispatch.apply_later_bubble

    def crash_on_second(session, ready, part, outcome, mid):
        if part == 1:
            raise RuntimeError("worker died between bubbles")
        return real(session, ready, part, outcome, mid)

    with monkeypatch.context() as m:
        m.setattr(dispatch, "apply_later_bubble", crash_on_second)
        say()  # the job is retried after the crash
    assert len(sends(meta)) == 2  # text and picture; the video was never tried again
    assert "SEND_UNCERTAIN" in open_handoff_reasons()


def test_an_echo_after_an_unknown_first_bubble_records_it_and_hands_off(meta, files):
    catalog_with({"text": "Watch", "files": [files["jpg"]]})
    meta.script({"path": "/me/messages", "status": 500})
    say()
    o = outbound()
    assert o.status == "uncertain" and len(sends(meta)) == 1
    post(wh.bot_echo("u1", "Watch", metadata=f"ob:{o.id}:0"))
    assert outbound().status == "sent"
    assert "SEND_UNCERTAIN" in open_handoff_reasons()


def test_echo_metadata_with_and_without_a_part():
    assert reconcile.parse_metadata("ob:12") == (12, 0)
    assert reconcile.parse_metadata("ob:12:3") == (12, 3)
    assert reconcile.parse_metadata("ob:x:1") is None
    assert reconcile.parse_metadata("other") is None
    assert reconcile.metadata(5) == "ob:5" and reconcile.metadata(5, 2) == "ob:5:2"


# --- saving --------------------------------------------------------------------------------------


def test_files_are_stored_once_by_content(files):
    assert stored("copy.jpg", JPEG) == files["jpg"]
    with transaction() as session, pytest.raises(media.BadFile, match="not a JPEG"):
        media.store(session, "page.html", b"<html><script>", flow.flow_user())


def test_a_version_naming_an_unknown_file_is_refused(files):
    ids = flow.make_catalog({"T_PLAIN": {"variants": {"en": {"text": "Plain"}}}})
    data = {"description": "", "variants": {"en": {"text": "x", "files": [999999999]}}}
    with transaction() as session, pytest.raises(versions.InvalidMessage, match="not stored"):
        versions.save_version(session, ids["T_PLAIN"], data, ids["user"])


def test_yaml_import_keeps_the_files(files):
    ids = catalog_with({"text": "Watch", "files": [files["jpg"]]}, files_first=True)
    with transaction() as session:
        exported = yaml_tool.export_messages(session, flow.PAGE)
    item = next(m for m in exported["messages"] if m["key"] == "T_FILES")
    assert item["variants"] == {"en": {"text": "Watch"}} and "files_first" not in item
    item["variants"]["en"]["text"] = "Watch now"
    with transaction() as session:
        yaml_tool.import_messages(session, flow.PAGE, {"messages": [item]}, ids["user"])
    version = sql(
        "SELECT v.variants, v.files_first FROM message_versions v JOIN messages m "
        "ON m.current_version_id = v.id WHERE m.id = :m", m=ids["T_FILES"],
    ).one()  # fmt: skip
    assert version.variants["en"] == {"text": "Watch now", "files": [files["jpg"]]}
    assert version.files_first is True


def test_meta_gets_a_generic_file_name_not_the_admins(meta, files):
    catalog_with({"files": [files["jpg"]]}, buttons=False)
    say()
    assert uploads(meta)[0]["filename"] == f"file{files['jpg']}.jpg"


def test_a_refused_copy_in_a_later_bubble_is_forgotten(meta, files):
    catalog_with({"text": "Watch", "files": [files["jpg"]]})
    meta.script({"path": "/me/messages"}, {"path": "/me/messages", "code": -1, "subcode": 2018012})
    say()
    assert "SEND_FAILED" in open_handoff_reasons()
    assert sql("SELECT count(*) FROM page_media").scalar() == 0  # uploaded again next time
    say(psid="u2")
    assert len(uploads(meta)) == 2


def test_an_echo_before_an_unknown_answer_lets_the_rest_follow(meta, files, monkeypatch):
    catalog_with({"text": "Watch", "files": [files["jpg"]]})
    real = dispatch.send

    def echo_then_timeout(ready, part=None):
        outcome, mid = real(ready, part)
        if part == 0:  # the echo is recorded first, then the answer is lost
            post(wh.bot_echo("u1", "Watch", metadata=f"ob:{ready.outbound_id}:0", mid=mid))
            return errors.Outcome(errors.UNCERTAIN, "ReadTimeout"), None
        return outcome, mid

    monkeypatch.setattr(dispatch, "send", echo_then_timeout)
    say()
    assert [kind(m) for m in sends(meta)] == ["text", "image"]
    assert outbound().parts_sent == 2 and conv().ownership == "bot"


def test_nothing_is_uploaded_for_a_reply_that_cannot_go_out(meta, files):
    catalog_with({"text": "Watch", "files": [files["jpg"]]})
    sql("INSERT INTO automation_blockers (kind, page_id) VALUES "
        "('MANUAL_PAUSE', :p)", p=flow.PAGE)  # fmt: skip
    say()
    assert uploads(meta) == [] and sends(meta) == []
    assert decisions()[-1].status in ("handed_off", "cancelled")


def test_an_unreadable_token_fails_the_upload_cleanly(files, monkeypatch):
    def broken(page_id):
        raise TokenKeyError("no key")

    monkeypatch.setattr(meta_graph, "graph", broken)
    with pytest.raises(media_upload.UploadFailed) as failed:
        media_upload.ensure(flow.PAGE, [files["jpg"]])
    assert (failed.value.outcome.kind, failed.value.outcome.reason) == ("auth", "token_key")
