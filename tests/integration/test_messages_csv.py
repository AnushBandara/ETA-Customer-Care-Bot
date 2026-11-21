"""Messages as a CSV file, against the real database (design §11.4).

The helpers are tested in tests/unit/test_messages_csv.py. The dashboard routes are in
tests/integration/test_screens.py.
"""

import csv
import io

import pytest
from sqlalchemy import text

from app.db.session import get_engine, transaction
from app.jobs import tasks
from app.messages import versions
from app.messages.versions import InvalidMessage
from app.tools import messages as tool
from app.tools import messages_csv as sheet
from tests.support.webhook import TEST_PAGE_ID

EMAIL = "admin@csv.test"
P = TEST_PAGE_ID  # the first Page (migration 0007)
MINE = "SELECT id FROM messages WHERE key LIKE 'T\\_%'"


def sql(statement: str, **params):
    with get_engine().begin() as conn:
        return conn.execute(text(statement), params)


@pytest.fixture(autouse=True)
def clean():
    yield
    sql(
        "DELETE FROM audit_log a USING messages m WHERE a.target_type = 'message' "
        "AND a.target_id = m.id::text AND m.key LIKE 'T\\_%'"
    )
    for table in ("message_triggers", "button_payloads"):
        sql(f"DELETE FROM {table} WHERE message_id IN ({MINE})")  # noqa: S608
    sql("UPDATE messages SET current_version_id = NULL WHERE key LIKE 'T\\_%'")
    sql(f"DELETE FROM message_versions WHERE message_id IN ({MINE})")  # noqa: S608
    sql("DELETE FROM messages WHERE key LIKE 'T\\_%'")
    sql("DELETE FROM allowed_link_domains WHERE domain LIKE '%.test'")
    sql("DELETE FROM users WHERE email = :e", e=EMAIL)


@pytest.fixture(autouse=True)
def published(monkeypatch):
    monkeypatch.setattr(tasks, "publish", lambda *args: True)


@pytest.fixture
def user() -> int:
    sql("INSERT INTO allowed_link_domains VALUES ('links.test') ON CONFLICT DO NOTHING")
    return sql(
        "INSERT INTO users (email, name, role, password_hash) VALUES (:e, 'A', 'admin', 'x') "
        "RETURNING id",
        e=EMAIL,
    ).scalar()


DOC = {
    "messages": [
        {
            "key": "T_OFFER",
            "name": "Offer the link",
            "model_available": True,
            "description": "Offers the link to a customer who asks how to get started.",
            "link_message": False,
            "variants": {
                "si": {"text": "හරි {first_name}, link එක ඕනද?", "text_no_name": "link එක ඕනද?"},
                "si-Latn": {"text": "+94 77 1234 | Link eka ona da?"},  # + and | in the text
            },
            "buttons": [
                {
                    "button_id": "T_YES",
                    "labels": {"si": "ඔව්", "si-Latn": "Ow"},
                    "target_key": "T_SEND",
                }
            ],
            "triggers": [{"phrase": "start | now", "language": "si-Latn"}],
        },
        {
            "key": "T_SEND",
            "name": "Send the link",
            "description": "Send the download link when the customer asks for it.",
            "link_message": True,
            "variants": {"en": {"text": "Here:\nhttps://get.links.test/app"}},
            "triggers": [
                {"phrase": "hari", "language": None, "after_key": "T_OFFER", "window_min": 30}
            ],
        },
        {"key": "T_DRAFT", "name": "Not written yet"},
    ]
}


def make(doc=DOC) -> None:
    with transaction() as session:
        user = session.scalar(text("SELECT id FROM users WHERE email = :e"), {"e": EMAIL})
        tool.import_messages(session, P, doc, user)


def exported() -> str:
    """The export, with only this test's messages."""
    with transaction() as session:
        rows = list(csv.reader(io.StringIO(sheet.export_csv(session, P), newline="")))
    out = io.StringIO()
    csv.writer(out).writerows([rows[0], *(r for r in rows[1:] if r[0].startswith("T_"))])
    return out.getvalue()


def load(text_: str, user: int) -> list[sheet.Change]:
    with transaction() as session:
        return sheet.import_csv(session, P, text_, user)


def problems(file_text: str, user: int) -> list[str]:
    with pytest.raises(InvalidMessage) as caught:
        load(file_text, user)
    return caught.value.errors


def outcomes(changes) -> dict[str, str]:
    return {c.key: c.outcome for c in changes}


def edit(file_text: str, key: str, **cells) -> str:
    """The file with some cells of one message's row replaced."""
    rows = list(csv.reader(io.StringIO(file_text, newline="")))
    header = rows[0]
    for row in rows[1:]:
        if row[0] == key:
            for column, value in cells.items():
                row[header.index(column)] = value
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return out.getvalue()


def current(key: str):
    return sql(
        "SELECT m.status, m.name, m.model_available, v.version, v.variants, v.buttons, "
        "v.triggers FROM messages m LEFT JOIN message_versions v ON v.id = m.current_version_id "
        "WHERE m.key = :k",
        k=key,
    ).one()


# --- Export ----------------------------------------------------------------------------------


def test_the_export_has_one_row_per_message_in_the_documented_columns(user):
    make()
    rows = list(csv.DictReader(io.StringIO(exported(), newline="")))
    assert [r["key"] for r in rows] == ["T_DRAFT", "T_OFFER", "T_SEND"]
    assert list(rows[0]) == list(sheet.COLUMNS)
    draft, offer, send = rows
    assert (draft["status"], draft["si_text"], draft["model_may_choose"]) == ("disabled", "", "")
    assert offer["model_may_choose"] == "yes" and send["link_message"] == "yes"
    assert offer["si_text"] == "හරි {first_name}, link එක ඕනද?"
    assert offer["si_text_no_name"] == "link එක ඕනද?"
    assert offer["si_latn_text"] == "'+94 77 1234 | Link eka ona da?"  # guarded from the sheet
    assert offer["buttons"] == "T_YES | T_SEND | ඔව් | Ow | "
    assert offer["triggers"] == "start \\| now | si-Latn |  | "
    assert send["en_text"] == "Here:\nhttps://get.links.test/app"
    assert send["triggers"] == "hari |  | T_OFFER | 30"


def test_archived_messages_are_not_exported(user):
    make()
    with transaction() as session:
        draft = session.scalar(text("SELECT id FROM messages WHERE key = 'T_DRAFT'"))
        versions.archive(session, draft, user)
    assert "T_DRAFT" not in exported()


# --- A file that was just exported changes nothing -------------------------------------------


def test_importing_an_export_changes_nothing_and_keeps_every_character(user):
    make()
    before = {k: tuple(current(k)) for k in ("T_OFFER", "T_SEND", "T_DRAFT")}
    changes = load(exported(), user)
    assert set(outcomes(changes).values()) == {"unchanged"} and len(changes) == 3
    assert {k: tuple(current(k)) for k in before} == before


def test_the_file_round_trips_through_excel_style_encodings(user):
    make()
    original = exported()
    semicolons = io.StringIO()  # Excel in some countries writes ; between cells
    csv.writer(semicolons, delimiter=";").writerows(csv.reader(io.StringIO(original, newline="")))
    for raw in (
        original.encode("utf-8-sig"),
        original.encode("utf-16"),
        semicolons.getvalue().encode("utf-8-sig"),
    ):
        assert set(outcomes(load(sheet.decode(raw), user)).values()) == {"unchanged"}


# --- Changing messages -----------------------------------------------------------------------


def test_a_changed_cell_makes_a_new_version_and_is_named_in_the_result(user):
    make()
    file_text = edit(
        exported(), "T_SEND", en_text="Here you go:\nhttps://get.links.test/app", link_message="no"
    )
    changes = load(file_text, user)
    assert outcomes(changes) == {
        "T_DRAFT": "unchanged", "T_OFFER": "unchanged", "T_SEND": "changed",
    }  # fmt: skip
    send = next(c for c in changes if c.key == "T_SEND")
    assert send.fields == ("link message", "en text")
    row = current("T_SEND")
    assert row.version == 2 and row.variants["en"]["text"].startswith("Here you go")
    assert current("T_OFFER").version == 1


def test_an_import_never_changes_the_status_and_rebuilds_the_lookups(user):
    make()
    with transaction() as session:
        send = session.scalar(text("SELECT id FROM messages WHERE key = 'T_SEND'"))
        offer = session.scalar(text("SELECT id FROM messages WHERE key = 'T_OFFER'"))
        versions.enable(session, offer, user)
        versions.enable(session, send, user)
    file_text = edit(
        exported(), "T_SEND", status="archived",
        triggers="hari |  | T_OFFER | 30\nokay | si-Latn | | ",
    )  # fmt: skip
    assert outcomes(load(file_text, user))["T_SEND"] == "changed"
    assert current("T_SEND").status == "enabled"  # the status column is only information
    phrases = (
        sql(
            "SELECT normalized_phrase FROM message_triggers WHERE message_id = :m ORDER BY 1",
            m=send,
        )
        .scalars()
        .all()
    )
    assert phrases == ["hari", "okay"]


def test_only_the_columns_in_the_file_change(user):
    make()
    before = current("T_OFFER")
    changes = load("key,si_latn_text\nT_OFFER,Hello\n", user)
    assert outcomes(changes) == {"T_OFFER": "changed"}
    after = current("T_OFFER")
    assert after.variants["si-Latn"] == {"text": "Hello"}
    assert after.variants["si"] == before.variants["si"]
    assert (after.buttons, after.triggers, after.model_available) == (
        before.buttons, before.triggers, before.model_available,
    )  # fmt: skip


def test_empty_cells_in_the_file_clear_things(user):
    make()
    changes = load(
        "key,model_may_choose,description,buttons,triggers,si_latn_text\nT_OFFER,no,,,,\n", user
    )
    assert changes[0].fields == (
        "model may choose", "description", "si-Latn text", "buttons", "triggers",
    )  # fmt: skip
    row = current("T_OFFER")
    assert (row.model_available, row.buttons, row.triggers) == (False, [], [])
    assert list(row.variants) == ["si"]


def test_clearing_a_language_text_removes_the_language_with_its_no_name_text(user):
    make()
    changes = load("key,si_text\nT_OFFER,\n", user)
    # The button's Sinhala label goes too: a button has labels only for the languages that remain.
    assert changes[0].fields == ("si text", "si text without name", "buttons")
    assert list(current("T_OFFER").variants) == ["si-Latn"]


def test_the_name_changes_and_a_blank_name_keeps_it(user):
    make()
    load("key,name\nT_OFFER,A better name\n", user)
    assert current("T_OFFER").name == "A better name"
    load("key,name\nT_OFFER,\n", user)
    assert current("T_OFFER").name == "A better name"


def test_a_rename_alone_is_listed_as_a_name_change(user):
    make()
    changes = load("key,name\nT_OFFER,A better name\n", user)
    assert changes == [sheet.Change("T_OFFER", "changed", ("name",))]


def test_a_message_with_no_version_can_be_renamed(user):
    make()
    changes = load("key,name\nT_DRAFT,Written soon\n", user)
    assert changes == [sheet.Change("T_DRAFT", "changed", ("name",))]
    assert current("T_DRAFT").name == "Written soon" and current("T_DRAFT").version is None
    assert outcomes(load("key,name\nT_DRAFT,Written soon\n", user)) == {"T_DRAFT": "unchanged"}
    errors = problems("key,name\nT_DRAFT," + "x" * 101 + "\n", user)
    assert errors == ["row 2 (T_DRAFT): name: 1-100 characters"]


def test_renaming_a_draft_goes_through_the_same_checks_as_any_change(user):
    make()
    with transaction() as session:
        draft = session.scalar(text("SELECT id FROM messages WHERE key = 'T_DRAFT'"))
        versions.rename(session, draft, "  Padded  ", user)
        versions.archive(session, draft, user)
    assert current("T_DRAFT").name == "Padded"
    with pytest.raises(InvalidMessage, match="archived messages cannot change"):
        load("key,name\nT_DRAFT,Nope\n", user)
    with transaction() as session, pytest.raises(InvalidMessage, match="no message 0"):
        versions.rename(session, 0, "x", user)
    assert sql("SELECT count(*) FROM audit_log WHERE action = 'message_rename'").scalar() >= 1


def test_a_message_with_no_version_gets_its_first_one(user):
    make()
    changes = load("key,en_text\nT_DRAFT,Hello there\n", user)
    assert changes == [sheet.Change("T_DRAFT", "changed", ("first version",))]
    assert current("T_DRAFT").version == 1 and current("T_DRAFT").status == "disabled"


# --- New messages ----------------------------------------------------------------------------


def test_new_messages_are_created_disabled(user):
    changes = load(
        "key,name,en_text,buttons\n"
        "T_NEW,A new one,Hello https://get.links.test/x,\n"
        "T_BARE,No text yet,,\n",
        user,
    )
    assert outcomes(changes) == {"T_NEW": "new", "T_BARE": "new"}
    assert (current("T_NEW").status, current("T_NEW").version) == ("disabled", 1)
    assert (current("T_BARE").status, current("T_BARE").version) == ("disabled", None)


def test_buttons_may_point_at_a_message_later_in_the_same_file(user):
    changes = load(
        "key,name,en_text,buttons\nT_A,First,Pick one,T_PICK | T_B | | | Go\nT_B,Second,Chosen,\n",
        user,
    )
    assert outcomes(changes) == {"T_A": "new", "T_B": "new"}
    assert current("T_A").buttons[0]["target_key"] == "T_B"


# --- Problems --------------------------------------------------------------------------------


def test_any_problem_rolls_back_the_whole_file_and_names_the_rows(user):
    make()
    file_text = (
        "key,name,en_text,model_may_choose\n"
        "T_SEND,Send the link,Changed https://get.links.test/app,\n"
        "T_BAD,,Nothing,\n"
        "T_OFFER,,Bad link https://evil.example/x,maybe\n"
        ",,orphan,\n"
    )
    with pytest.raises(InvalidMessage) as caught:
        load(file_text, user)
    errors = caught.value.errors
    assert "row 4 (T_OFFER): model_may_choose: write yes or no" in errors
    assert "row 5: key is empty" in errors
    assert current("T_SEND").version == 1
    assert sql("SELECT 1 FROM messages WHERE key = 'T_BAD'").first() is None


def test_import_errors_name_the_row_of_the_message(user):
    make()
    cases = {
        "key,name,en_text\nT_NEW,,Hello\n": "row 2 (T_NEW): name: 1-100 characters",
        "key,en_text\nT_SEND,See https://evil.example/x\n": "row 2 (T_SEND): link "
        "https://evil.example/x: domain evil.example is not in the allowed list",
        "key,en_text\nT_SEND,a\nT_SEND,b\n": "row 2 (T_SEND): listed twice in the file",
        "key,buttons\nT_SEND,B | T_NOPE | | | Go\n": "row 2 (T_SEND): "
        "buttons[1].target_key: no message T_NOPE",
    }
    for file_text, expected in cases.items():
        with pytest.raises(InvalidMessage) as caught:
            load(file_text, user)
        assert expected in caught.value.errors, (file_text, caught.value.errors)
    assert current("T_SEND").version == 1


def test_a_huge_number_of_minutes_is_an_error_not_a_crash(user):
    make()
    with transaction() as session:
        send = session.scalar(text("SELECT id FROM messages WHERE key = 'T_SEND'"))
        offer = session.scalar(text("SELECT id FROM messages WHERE key = 'T_OFFER'"))
        versions.enable(session, offer, user)
        versions.enable(session, send, user)  # an enabled message writes its triggers at once
    for minutes in ("99999999999999999999", "100001", "9" * 5000):
        errors = problems(f"key,triggers\nT_SEND,hari | | T_OFFER | {minutes}\n", user)
        assert errors == [
            "row 2 (T_SEND): triggers[1].window_min: a whole number of minutes, 1 to 100000"
        ]
    assert current("T_SEND").version == 1


def test_a_clash_with_another_enabled_message_is_refused(user):
    make()
    with transaction() as session:
        offer = session.scalar(text("SELECT id FROM messages WHERE key = 'T_OFFER'"))
        versions.enable(session, offer, user)
    with pytest.raises(InvalidMessage) as caught:
        load("key,triggers\nT_SEND,start now | si-Latn | | \n", user)
    assert any("already triggers enabled message T_OFFER" in e for e in caught.value.errors)
