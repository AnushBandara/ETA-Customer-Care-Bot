"""The test stack is up and reachable with the test settings. Run `make test-up` first."""

import pytest
import redis
from sqlalchemy import create_engine, text

from app.config import get_settings


def test_postgres_16_reachable():
    engine = create_engine(get_settings().database_dsn)
    try:
        with engine.connect() as conn:
            assert conn.execute(text("SHOW server_version")).scalar().startswith("16.")
            assert conn.execute(text("SELECT current_database()")).scalar() == "eta"
    finally:
        engine.dispose()


def test_redis_reachable_and_password_required():
    client = redis.Redis.from_url(get_settings().redis_dsn)
    try:
        assert client.ping()
    finally:
        client.close()

    anonymous = redis.Redis.from_url("redis://127.0.0.1:56379/0")
    try:
        with pytest.raises(redis.AuthenticationError):
            anonymous.ping()
    finally:
        anonymous.close()
