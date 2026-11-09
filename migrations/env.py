"""Alembic environment. Connects with the app's own engine, so it reads Settings."""

from logging.config import fileConfig

from alembic import context

import app.db.models  # noqa: F401  registers every table
from app.db.base import Base
from app.db.session import get_engine

config = context.config
# Tests set configure_logger=False so pytest keeps its own logging setup.
if config.config_file_name and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

SCHEMAS = {None, "public", "eval"}


def include_name(name, type_, parent_names):
    # Autogenerate looks only at our schemas.
    return type_ != "schema" or name in SCHEMAS


def run_migrations_online() -> None:
    with get_engine().connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            include_schemas=True,
            include_name=include_name,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("Offline (--sql) mode is not supported. Run against a database.")
run_migrations_online()
