"""Database engine and sessions. One engine per process, created on first use."""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings

# Objects stay readable after commit, for example to pass an id to a job.
SessionLocal = sessionmaker(expire_on_commit=False)


@lru_cache
def get_engine() -> Engine:
    # Sessions run in UTC, so date_trunc('month', now()) means the UTC month (design §6, §15).
    # connect_timeout: an unreachable database fails fast instead of hanging for minutes.
    # hide_parameters: error messages never carry customer text or names (design §17.1).
    return create_engine(
        get_settings().database_dsn,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"options": "-c timezone=UTC", "connect_timeout": 5},
    )


@contextmanager
def transaction() -> Iterator[Session]:
    """A session in one transaction: commits when the block ends, rolls back on an exception."""
    with SessionLocal(bind=get_engine()) as session, session.begin():
        yield session
