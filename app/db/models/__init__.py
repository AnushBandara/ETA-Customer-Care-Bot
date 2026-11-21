"""Importing this package registers every table on Base.metadata."""

from app.db.models import (  # noqa: F401
    budget,
    conversations,
    decisions,
    eval,
    handoffs,
    jobs,
    media,
    messages,
    pages,
    system,
    users,
)
