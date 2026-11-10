"""The B2 draft seed files load through the real import code (plan B2.5). Each test runs in
a transaction that is rolled back, so the test database keeps its own catalog and terms."""

from pathlib import Path

import pytest
import yaml
from sqlalchemy import func, select, text

from app.db.models.messages import Message, SensitiveTerm
from app.db.models.users import User
from app.db.session import SessionLocal, get_engine, transaction
from app.tools import sensitive
from app.tools.messages import import_messages

SEED = Path(__file__).parents[2] / "seed"


def load(name: str):
    return yaml.safe_load((SEED / name).read_text(encoding="utf-8"))


@pytest.fixture
def db():
    with SessionLocal(bind=get_engine()) as session:
        user = User(email="seed@rows.test", name="S", role="admin", password_hash="x")
        session.add(user)
        session.flush()
        yield session, user.id
        session.rollback()


def test_the_draft_messages_import_disabled(db):
    session, user = db
    session.execute(text("DELETE FROM messages WHERE key IN ('OPENER_ANSWER', 'OFFER_LINK', "
                         "'SEND_LINK', 'REGISTRATION_STEPS')"))  # fmt: skip
    counts = import_messages(session, load("messages.yaml"), user)
    assert counts["created"] == 4
    statuses = dict(session.execute(
        select(Message.key, Message.status).where(Message.key.in_(
            ("OPENER_ANSWER", "OFFER_LINK", "SEND_LINK", "REGISTRATION_STEPS")))
    ).all())  # fmt: skip
    assert set(statuses.values()) == {"disabled"}


def test_the_draft_terms_replace_the_list(db):
    session, user = db
    count = sensitive.import_terms(session, load("sensitive_terms.yaml"), user)
    assert session.scalar(select(func.count()).select_from(SensitiveTerm)) == count
    assert not session.scalar(select(func.count()).where(SensitiveTerm.normalized_term == "salli"))


def test_the_command_checks_the_user_and_the_file(tmp_path, capsys):
    path = tmp_path / "terms.yaml"
    path.write_text("topics: {human: {any: [admin]}}")
    assert sensitive.main(["import", str(path), "--user", "nobody@rows.test"]) == 1
    assert "Nothing imported: no user nobody@rows.test" in capsys.readouterr().err
    path.write_text("topics: [")
    assert sensitive.main(["import", str(path), "--user", "x@rows.test"]) == 1
    assert sensitive.main(["import", str(tmp_path / "missing.yaml"), "--user", "x"]) == 1


def test_the_command_imports(tmp_path, capsys):
    with transaction() as session:
        before = [
            (t.normalized_term, t.topic, t.language) for t in session.scalars(select(SensitiveTerm))
        ]
        session.add(User(email="terms@rows.test", name="T", role="admin", password_hash="x"))
    path = tmp_path / "terms.yaml"
    path.write_text("topics: {human: {any: [admin, agent]}}")
    try:
        assert sensitive.main(["import", str(path), "--user", "Terms@rows.test"]) == 0
        assert "Imported 2 sensitive terms" in capsys.readouterr().out
        with transaction() as session:
            assert session.scalar(select(func.count()).select_from(SensitiveTerm)) == 2
    finally:
        with transaction() as session:
            session.execute(text("DELETE FROM sensitive_terms"))
            session.add_all(
                SensitiveTerm(normalized_term=t, topic=p, language=lang) for t, p, lang in before
            )
            session.execute(text("DELETE FROM audit_log WHERE action = 'terms_import'"))
            session.execute(text("DELETE FROM users WHERE email = 'terms@rows.test'"))
