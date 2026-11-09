"""Declarative base and shared column types for the data model (design §6)."""

from datetime import datetime
from typing import Annotated, Any

from sqlalchemy import TIMESTAMP, BigInteger, Identity, MetaData, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, mapped_column

# Same names PostgreSQL picks itself, so the schema reads like the design's SQL.
NAMING_CONVENTION = {
    "ix": "%(table_name)s_%(column_0_N_name)s_idx",
    "uq": "%(table_name)s_%(column_0_N_name)s_key",
    "ck": "%(table_name)s_%(constraint_name)s_check",
    "fk": "%(table_name)s_%(column_0_name)s_fkey",
    "pk": "%(table_name)s_pkey",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    # Design §6: ids are bigint, times are timestamptz (UTC), text is unbounded.
    # Columns the design declares as int spell out Integer.
    type_annotation_map = {
        int: BigInteger,
        str: Text,
        datetime: TIMESTAMP(timezone=True),
        Any: JSONB,
    }


IdPk = Annotated[int, mapped_column(Identity(always=True), primary_key=True)]
CreatedAt = Annotated[datetime, mapped_column(server_default=func.now())]
# onupdate covers ORM updates. Hand-written UPDATE statements set updated_at themselves.
UpdatedAt = Annotated[datetime, mapped_column(server_default=func.now(), onupdate=func.now())]

# Schemas that migrations own. Used by migrations/env.py and the drift test.
SCHEMAS = {None, "public", "eval"}


def include_name(name: str | None, type_: str, parent_names: object) -> bool:
    return type_ != "schema" or name in SCHEMAS
