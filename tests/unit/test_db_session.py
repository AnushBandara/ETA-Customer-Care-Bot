"""Engine settings and the transaction() helper, without Docker (SQLite stands in)."""

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.db import session as db_session


@pytest.fixture
def fresh_engine_cache():
    db_session.get_engine.cache_clear()
    yield
    db_session.get_engine.cache_clear()


@pytest.fixture
def sqlite_engine(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE t (v INTEGER)"))
    monkeypatch.setattr(db_session, "get_engine", lambda: engine)
    yield engine
    engine.dispose()


def _values(engine):
    with engine.connect() as conn:
        return [row.v for row in conn.execute(text("SELECT v FROM t"))]


def test_one_engine_from_settings_dsn(fresh_engine_cache):
    engine = db_session.get_engine()
    assert engine.url.render_as_string(hide_password=False) == get_settings().database_dsn
    assert engine.dialect.name == "postgresql"
    assert db_session.get_engine() is engine
    engine.dispose()


def test_engine_pings_and_uses_utc(fresh_engine_cache, monkeypatch):
    captured = {}
    monkeypatch.setattr(db_session, "create_engine", lambda url, **kw: captured.update(kw))
    db_session.get_engine()
    assert captured["pool_pre_ping"] is True
    assert captured["connect_args"] == {"options": "-c timezone=UTC", "connect_timeout": 5}


def test_transaction_commits(sqlite_engine):
    with db_session.transaction() as s:
        s.execute(text("INSERT INTO t VALUES (1)"))
    assert _values(sqlite_engine) == [1]


def test_transaction_rolls_back_on_error(sqlite_engine):
    with pytest.raises(RuntimeError), db_session.transaction() as s:
        s.execute(text("INSERT INTO t VALUES (2)"))
        raise RuntimeError("boom")
    assert _values(sqlite_engine) == []


def test_objects_readable_after_commit():
    assert db_session.SessionLocal.kw["expire_on_commit"] is False
