"""transaction() against the test PostgreSQL. Run `make test-up` first."""

import pytest
from sqlalchemy import text

from app.db.session import get_engine, transaction


@pytest.fixture
def scratch_table():
    with get_engine().begin() as conn:
        conn.execute(text("CREATE TABLE s1_scratch (v int)"))
    yield
    with get_engine().begin() as conn:
        conn.execute(text("DROP TABLE s1_scratch"))


def _values():
    with get_engine().connect() as conn:
        return conn.execute(text("SELECT v FROM s1_scratch ORDER BY v")).scalars().all()


def test_session_timezone_is_utc():
    with transaction() as s:
        assert s.execute(text("SHOW TimeZone")).scalar() == "UTC"


def test_commit_and_rollback(scratch_table):
    with transaction() as s:
        s.execute(text("INSERT INTO s1_scratch VALUES (1)"))
    with pytest.raises(RuntimeError), transaction() as s:
        s.execute(text("INSERT INTO s1_scratch VALUES (2)"))
        raise RuntimeError("boom")
    assert _values() == [1]
