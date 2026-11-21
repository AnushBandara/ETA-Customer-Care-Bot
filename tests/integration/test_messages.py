"""Message versions, lookups, disable effects, and YAML import/export (plan S6.6).

Against the real database. Pure validation and rendering are in tests/unit/test_messages.py.
"""

import threading
import time

import pytest
import yaml
from sqlalchemy import text

from app.db.session import get_engine, transaction
from app.jobs import tasks
from app.jobs.locks import conversation_lock
from app.messages import versions
from app.messages.versions import InvalidMessage
from app.tools import messages as tool

PAGE = "p-messages"
EMAIL = "admin@messages.test"
MINE = "SELECT id FROM messages WHERE key LIKE 'T\\_%'"


def sql(statement: str, **params):
    with get_engine().begin() as conn:
        return conn.execute(text(statement), params)


@pytest.fixture(autouse=True)
def clean():
    sql("INSERT INTO pages (id, name) VALUES (:p, 'Messages') ON CONFLICT DO NOTHING", p=PAGE)
    yield
    sql(
        "DELETE FROM audit_log a USING messages m WHERE a.target_type = 'message' "
        "AND a.target_id = m.id::text AND m.key LIKE 'T\\_%'"
    )
    sql(
        "DELETE FROM audit_log a USING handoffs h, conversations c WHERE a.target_type = 'handoff' "
        "AND a.target_id = h.id::text AND c.id = h.conversation_id AND c.page_id = :p",
        p=PAGE,
    )
    convs = "SELECT id FROM conversations WHERE page_id = :p"
    for table in ("jobs", "contact_labels", "handoffs", "outbound_messages", "decisions", "events"):
        sql(f"DELETE FROM {table} WHERE conversation_id IN ({convs})", p=PAGE)  # noqa: S608
    sql("DELETE FROM conversations WHERE page_id = :p", p=PAGE)
    for table in ("message_triggers", "button_payloads"):
        sql(f"DELETE FROM {table} WHERE message_id IN ({MINE})")  # noqa: S608
    sql("UPDATE messages SET current_version_id = NULL WHERE key LIKE 'T\\_%'")
    sql(f"DELETE FROM message_versions WHERE message_id IN ({MINE})")  # noqa: S608
    sql("DELETE FROM messages WHERE key LIKE 'T\\_%'")
    sql("DELETE FROM allowed_link_domains WHERE domain LIKE '%.test'")
    sql("DELETE FROM users WHERE email = :e", e=EMAIL)
    sql("DELETE FROM languages WHERE NOT builtin")
    sql("DELETE FROM pages WHERE id LIKE 'p-messages%'")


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


def data(**changes):
    out = {
        "description": "",
        "model_available": False,
        "variants": {
            "si": {"text": "හරි {first_name} https://get.links.test/a", "text_no_name": "හරි"},
            "en": {"text": "Here https://links.test/a"},
        },
        "buttons": [],
        "triggers": [{"phrase": "Link eka!", "language": "si-Latn"}],
    }
    out.update(changes)
    return out


def run(fn, *args):
    with transaction() as session:
        return fn(session, *args)


def make(user, key="T_SEND", enable=False, **changes) -> int:
    with transaction() as session:
        message = versions.create_message(session, PAGE, key, f"name {key}", user)
        versions.save_version(session, message.id, data(**changes), user)
        if enable:
            versions.enable(session, message.id, user)
        return message.id


def message(message_id):
    return sql("SELECT * FROM messages WHERE id = :m", m=message_id).one()


def triggers(message_id):
    return sql(
        "SELECT normalized_phrase, language, after_message_id, window_min FROM message_triggers "
        "WHERE message_id = :m ORDER BY normalized_phrase",
        m=message_id,
    ).all()


def payloads(message_id):
    rows = sql("SELECT payload FROM button_payloads WHERE message_id = :m", m=message_id)
    return sorted(rows.scalars())


def audit(message_id):
    return sql(
        "SELECT action, details FROM audit_log WHERE target_type = 'message' AND target_id = :m "
        "ORDER BY id",
        m=str(message_id),
    ).all()


def version_count(message_id) -> int:
    return sql("SELECT count(*) FROM message_versions WHERE message_id = :m", m=message_id).scalar()


# --- create and save ---------------------------------------------------------------------


def test_create_message_is_disabled_without_a_version(user):
    message_id = run(lambda s: versions.create_message(s, PAGE, "T_NEW", " New ", user).id)
    m = message(message_id)
    assert (m.key, m.name, m.status, m.current_version_id, m.created_by) == (
        "T_NEW",
        "New",
        "disabled",
        None,
        user,
    )
    assert [a.action for a in audit(message_id)] == ["message_create"]


@pytest.mark.parametrize(
    ("key", "name", "error"),
    [
        ("t_lower", "x", "key:"),
        ("T", "x", "key:"),
        ("T_DUP", "x", "already exists"),
        ("T_OK", "", "name:"),
        ("T_OK", "x" * 101, "name:"),
    ],
)
def test_create_message_rejects(user, key, name, error):
    run(lambda s: versions.create_message(s, PAGE, "T_DUP", "dup", user))
    with pytest.raises(InvalidMessage) as caught:
        run(lambda s: versions.create_message(s, PAGE, key, name, user))
    assert any(error in e for e in caught.value.errors)


def test_keys_are_never_reused_even_after_archive(user):
    message_id = make(user, "T_OLD")
    run(versions.archive, message_id, user)
    with pytest.raises(InvalidMessage, match="already exists"):
        run(lambda s: versions.create_message(s, PAGE, "T_OLD", "again", user))


def test_versions_count_up_and_become_current(user):
    message_id = make(user)
    second = run(versions.save_version, message_id, data(name="Renamed"), user)
    rows = sql(
        "SELECT version, created_by, links, triggers FROM message_versions "
        "WHERE message_id = :m ORDER BY version",
        m=message_id,
    ).all()
    assert [r.version for r in rows] == [1, 2]
    m = message(message_id)
    assert (m.current_version_id, m.name, m.model_available) == (second.id, "Renamed", False)
    first = rows[0]
    assert first.created_by == user
    assert first.links == ["https://get.links.test/a", "https://links.test/a"]
    assert first.triggers == [
        {"phrase": "Link eka!", "language": "si-Latn", "after_key": None, "window_min": None}
    ]
    assert [(a.action, a.details) for a in audit(message_id)] == [
        ("message_create", {"key": "T_SEND"}),
        ("message_save", {"version": 1}),
        ("message_save", {"version": 2}),
    ]


def test_stored_version_keeps_known_fields_only(user):
    variants = {"en": {"text": "Hi", "junk": "x"}}
    message_id = make(user, variants=variants, description="  rules only  ", unknown_field=1)
    v = sql(
        "SELECT v.* FROM message_versions v JOIN messages m ON m.current_version_id = v.id "
        "WHERE m.id = :m",
        m=message_id,
    ).one()
    assert (v.variants, v.description) == ({"en": {"text": "Hi"}}, "rules only")


def test_invalid_version_saves_nothing(user):
    message_id = make(user)
    with pytest.raises(InvalidMessage) as caught:
        run(versions.save_version, message_id, data(variants={"en": {"text": "{bad}"}}), user)
    assert caught.value.errors == ["variants.en.text: placeholder {bad} is not allowed"]
    assert version_count(message_id) == 1


def test_model_available_needs_a_description(user):
    message_id = make(user)
    with pytest.raises(InvalidMessage, match="description"):
        run(versions.save_version, message_id, data(model_available=True), user)
    run(versions.save_version, message_id, data(model_available=True, description="x" * 25), user)
    assert message(message_id).model_available is True


def test_unknown_message(user):
    with pytest.raises(InvalidMessage, match="no message"):
        run(versions.save_version, -1, data(), user)


# --- lookups follow the status -----------------------------------------------------------


def test_triggers_and_payloads_exist_only_while_enabled(user):
    make(user, "T_STEPS")
    button = {
        "button_id": "T_STEPS_BTN",
        "labels": {"si": "පියවර", "en": "Steps"},
        "target_key": "T_STEPS",
    }
    message_id = make(user, buttons=[button])
    assert (triggers(message_id), payloads(message_id)) == ([], [])

    run(versions.enable, message_id, user)
    assert triggers(message_id) == [("link eka", "si-Latn", None, None)]
    assert payloads(message_id) == ["BTN:T_STEPS_BTN"]
    assert message(message_id).status == "enabled"

    # A save while enabled is live at once.
    new = data(triggers=[{"phrase": "link denna"}], buttons=[])
    run(versions.save_version, message_id, new, user)
    assert triggers(message_id) == [("link denna", None, None, None)]
    assert payloads(message_id) == []

    run(versions.disable, message_id, user)
    assert (triggers(message_id), payloads(message_id)) == ([], [])
    assert message(message_id).status == "disabled"


def test_enabled_message_with_buttons_and_no_triggers(user):
    button = {"button_id": "T_ONLY_BTN", "labels": {"si": "a", "en": "b"}, "target_key": "T_SEND"}
    message_id = make(user, enable=True, triggers=[], buttons=[button])
    assert (triggers(message_id), payloads(message_id)) == ([], ["BTN:T_ONLY_BTN"])


def test_context_trigger_points_at_the_after_message(user):
    offer = make(user, "T_OFFER")
    message_id = make(
        user,
        enable=True,
        triggers=[
            {"phrase": "HARI!", "after_key": "T_OFFER", "window_min": 30},
            {"phrase": "hari", "language": "en"},
        ],
    )
    assert triggers(message_id) == [("hari", None, offer, 30), ("hari", "en", None, None)]


def test_enable_checks_again_against_other_enabled_messages(user):
    first = make(user, "T_FIRST")  # disabled, so its trigger is free
    make(user, "T_SECOND", enable=True)  # the same trigger, enabled first
    with pytest.raises(InvalidMessage, match="already triggers enabled message T_SECOND"):
        run(versions.enable, first, user)
    assert message(first).status == "disabled"


def test_enable_needs_a_version(user):
    message_id = run(lambda s: versions.create_message(s, PAGE, "T_EMPTY", "empty", user).id)
    with pytest.raises(InvalidMessage, match="save a version"):
        run(versions.enable, message_id, user)


def test_archive_only_from_disabled(user):
    message_id = make(user, enable=True)
    with pytest.raises(InvalidMessage, match="disable the message"):
        run(versions.archive, message_id, user)
    run(versions.disable, message_id, user)
    run(versions.archive, message_id, user)
    assert message(message_id).status == "archived"
    for action in (versions.enable, versions.disable, versions.archive):
        with pytest.raises(InvalidMessage):
            run(action, message_id, user)
    with pytest.raises(InvalidMessage, match="archived"):
        run(versions.save_version, message_id, data(), user)
    assert [a.action for a in audit(message_id)][-2:] == ["message_disable", "message_archive"]


def test_load_catalog(user):
    button = {"button_id": "T_ON_BTN", "labels": {"si": "a", "en": "b"}, "target_key": "T_ON"}
    make(user, "T_ON", enable=True, buttons=[button])
    make(user, "T_OFF", triggers=[{"phrase": "other"}])
    catalog = run(versions.load_catalog, PAGE)
    assert {"T_ON", "T_OFF"} <= catalog.keys
    mine = [t for t in catalog.triggers if t.owner.startswith("T_")]
    assert [(t.phrase, t.language, t.after_key, t.owner) for t in mine] == [
        ("link eka", "si-Latn", None, "T_ON")
    ]
    assert catalog.button_ids["T_ON_BTN"] == "T_ON"
    assert "links.test" in catalog.link_domains


# --- disable effects ---------------------------------------------------------------------


def outbound(conv: int, message_id: int, status: str, n: int) -> int:
    event = sql(
        "INSERT INTO events (page_id, source_key, conversation_id, kind, direction, meta_ts) "
        "VALUES (:p, :k, :c, 'text', 'in', now()) RETURNING id",
        p=PAGE,
        k=f"e{n}",
        c=conv,
    ).scalar()
    decision = sql(
        "INSERT INTO decisions (conversation_id, trigger_event_id, revision, path, status, "
        "message_id) VALUES (:c, :e, 1, 'rule', 'selected', :m) RETURNING id",
        c=conv,
        e=event,
        m=message_id,
    ).scalar()
    return sql(
        "INSERT INTO outbound_messages (decision_id, conversation_id, message_id, status) "
        "VALUES (:d, :c, :m, :s) RETURNING id",
        d=decision,
        c=conv,
        m=message_id,
        s=status,
    ).scalar()


def test_disable_waits_for_a_busy_handler_without_deadlock(user):
    # A handler holds the conversation lock and inserts rows that reference the message. The
    # foreign-key check must not wait on disable(), which is waiting for the handler's lock.
    message_id = make(user, enable=True)
    conv = sql(
        "INSERT INTO conversations (page_id, psid) VALUES (:p, 'busy') RETURNING id", p=PAGE
    ).scalar()
    outbound(conv, message_id, "queued", 1)
    result = {}

    def admin():
        try:
            result["handed_off"] = run(versions.disable, message_id, user)
        except Exception as exc:  # noqa: BLE001
            result["error"] = exc

    with transaction() as handler:
        assert conversation_lock(handler, conv)
        worker = threading.Thread(target=admin)
        worker.start()
        time.sleep(0.5)  # disable() is now waiting for the conversation lock
        event = handler.execute(
            text(
                "INSERT INTO events (page_id, source_key, conversation_id, kind, direction, "
                "meta_ts) VALUES (:p, 'busy-2', :c, 'text', 'in', now()) RETURNING id"
            ),
            {"p": PAGE, "c": conv},
        ).scalar()
        handler.execute(
            text(
                "INSERT INTO decisions (conversation_id, trigger_event_id, revision, path, "
                "status, message_id) VALUES (:c, :e, 2, 'rule', 'selected', :m)"
            ),
            {"c": conv, "e": event, "m": message_id},
        )
    worker.join(10)
    assert result == {"handed_off": 1}


def test_disable_cancels_unsent_replies_and_hands_off(user):
    message_id = make(user, enable=True)
    other = make(user, "T_OTHER", triggers=[])
    a, b, c = (
        sql(
            "INSERT INTO conversations (page_id, psid) VALUES (:p, :u) RETURNING id", p=PAGE, u=u
        ).scalar()
        for u in ("a", "b", "c")
    )
    rows = {
        "a queued": outbound(a, message_id, "queued", 1),
        "b authorized": outbound(b, message_id, "authorized", 2),
        "c sent": outbound(c, message_id, "sent", 3),
        "c other message": outbound(c, other, "queued", 4),
    }

    assert run(versions.disable, message_id, user) == 2

    status = {
        name: sql("SELECT status FROM outbound_messages WHERE id = :o", o=o).scalar()
        for name, o in rows.items()
    }
    assert status == {
        "a queued": "cancelled",
        "b authorized": "cancelled",
        "c sent": "sent",
        "c other message": "queued",
    }
    for conv in (a, b):
        h = sql("SELECT * FROM handoffs WHERE conversation_id = :c", c=conv).one()
        assert (h.status, h.primary_reason) == ("open", "MESSAGE_DISABLED")
        assert sql("SELECT ownership FROM conversations WHERE id = :c", c=conv).scalar() == "human"
    assert sql("SELECT count(*) FROM handoffs WHERE conversation_id = :c", c=c).scalar() == 0
    assert audit(message_id)[-1].details == {"handed_off": 2}


# --- YAML import and export --------------------------------------------------------------

DOC = {
    "link_domains": ["Links.test"],
    "messages": [
        {
            "key": "T_OFFER",
            "name": "Offer the link",
            "model_available": False,
            "description": "",
            "link_message": False,
            "variants": {
                "si": {"text": "හරි {first_name}, link එක ඕනද?", "text_no_name": "link එක ඕනද?"},
                "si-Latn": {"text": "Link eka ona da?"},
            },
            "buttons": [
                {
                    "button_id": "T_YES",
                    "labels": {"si": "ඔව්", "si-Latn": "Ow"},
                    "target_key": "T_SEND",  # defined later in the file
                }
            ],
            "triggers": [],
        },
        {
            "key": "T_SEND",
            "name": "Send the link",
            "model_available": True,
            "description": "Send the download link when the customer asks for it.",
            "link_message": True,
            "variants": {"en": {"text": "Here: https://get.links.test/app"}},
            "buttons": [],
            "triggers": [
                {"phrase": "hari", "language": None, "after_key": "T_OFFER", "window_min": 30}
            ],
        },
        {"key": "T_DRAFT", "name": "Not written yet"},
    ],
}


def copy(doc):
    return yaml.safe_load(yaml.safe_dump(doc))


def mine(exported):
    return [m for m in exported["messages"] if m["key"].startswith("T_")]


def test_import_creates_disabled_messages_and_round_trips(user):
    assert run(tool.import_messages, PAGE, DOC, user) == {"created": 3, "saved": 2, "unchanged": 0}
    statuses = sql("SELECT key, status FROM messages WHERE key LIKE 'T\\_%' ORDER BY key").all()
    assert [tuple(r) for r in statuses] == [
        ("T_DRAFT", "disabled"),
        ("T_OFFER", "disabled"),
        ("T_SEND", "disabled"),
    ]
    exported = run(tool.export_messages, PAGE)
    assert "links.test" in exported["link_domains"]
    source = {m["key"]: m for m in DOC["messages"]}
    for item in mine(exported):
        assert item == source[item["key"]], item["key"]

    # Importing the export again changes nothing. T_DRAFT has no variants, so it is skipped.
    again = {"link_domains": exported["link_domains"], "messages": mine(exported)}
    assert run(tool.import_messages, PAGE, again, user) == {
        "created": 0,
        "saved": 0,
        "unchanged": 2,
    }


def test_import_saves_a_new_version_when_content_changes(user):
    run(tool.import_messages, PAGE, DOC, user)
    changed = copy(DOC)
    changed["messages"][1]["variants"]["en"]["text"] = "New: https://get.links.test/app"
    assert run(tool.import_messages, PAGE, changed, user) == {
        "created": 0,
        "saved": 1,
        "unchanged": 1,
    }


def test_import_keeps_the_status_of_existing_messages(user):
    run(tool.import_messages, PAGE, DOC, user)
    send = sql("SELECT id FROM messages WHERE key = 'T_SEND'").scalar()
    run(versions.enable, send, user)
    changed = copy(DOC)
    changed["messages"][1]["name"] = "Renamed"
    run(tool.import_messages, PAGE, changed, user)
    assert (message(send).status, message(send).name) == ("enabled", "Renamed")


def test_import_errors_roll_back_the_whole_file(user):
    bad = copy(DOC)
    bad["messages"][1]["variants"]["en"]["text"] = "http://get.links.test/app {name}"
    bad["messages"] += [{"key": "lower"}, "not a mapping"]
    with pytest.raises(InvalidMessage) as caught:
        run(tool.import_messages, PAGE, bad, user)
    found = "\n".join(caught.value.errors)
    assert "T_SEND: link http://get.links.test/app: must start with https://" in found
    assert "T_SEND: variants.en.text: placeholder {name}" in found
    assert "lower: key:" in found
    assert "messages[5]: needs a key" in found
    assert sql("SELECT count(*) FROM messages WHERE key LIKE 'T\\_%'").scalar() == 0


@pytest.mark.parametrize(
    ("doc", "error"),
    [
        ([], "messages"),
        ({"messages": "x"}, "messages"),
        ({"messages": [], "link_domains": ["https://x.test"]}, "link_domains"),
        ({"messages": [], "link_domains": "x.test"}, "link_domains"),
    ],
)
def test_import_rejects_bad_files(user, doc, error):
    with pytest.raises(InvalidMessage, match=error):
        run(tool.import_messages, PAGE, doc, user)


def test_import_rejects_a_key_listed_twice(user):
    doubled = copy(DOC)
    doubled["messages"].append(copy(DOC["messages"][1]))
    with pytest.raises(InvalidMessage, match="T_SEND: listed twice in the file"):
        run(tool.import_messages, PAGE, doubled, user)


def test_cli_import_and_export(user, tmp_path, capsys):
    source = tmp_path / "messages.yaml"
    source.write_text(yaml.safe_dump(DOC, allow_unicode=True), encoding="utf-8")
    assert tool.main(["import", str(source), "--user", EMAIL, "--page", PAGE]) == 0
    assert "3 created, 2 saved, 0 unchanged" in capsys.readouterr().out

    out = tmp_path / "export.yaml"
    assert tool.main(["export", "--out", str(out), "--page", PAGE]) == 0
    written = out.read_text(encoding="utf-8")
    assert {m["key"] for m in mine(yaml.safe_load(written))} == {"T_OFFER", "T_SEND", "T_DRAFT"}
    assert "හරි {first_name}" in written  # Sinhala stays readable

    assert tool.main(["export", "--page", PAGE]) == 0
    assert "T_SEND" in capsys.readouterr().out


def test_cli_import_failures(user, tmp_path, capsys):
    source = tmp_path / "messages.yaml"
    source.write_text(yaml.safe_dump(DOC), encoding="utf-8")
    assert tool.main(["import", str(source), "--user", "nobody@x.test", "--page", PAGE]) == 1
    assert "no active user" in capsys.readouterr().err

    assert (
        tool.main(["import", str(tmp_path / "missing.yaml"), "--user", EMAIL, "--page", PAGE]) == 1
    )
    assert "cannot read" in capsys.readouterr().err

    source.write_text("messages: [", encoding="utf-8")
    assert tool.main(["import", str(source), "--user", EMAIL, "--page", PAGE]) == 1
    assert "cannot read" in capsys.readouterr().err

    source.write_text(yaml.safe_dump({"messages": [{"key": "bad"}]}), encoding="utf-8")
    assert tool.main(["import", str(source), "--user", EMAIL, "--page", PAGE]) == 1
    assert "nothing imported" in capsys.readouterr().err
    assert sql("SELECT count(*) FROM messages WHERE key LIKE 'T\\_%'").scalar() == 0
