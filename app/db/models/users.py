"""Staff accounts, dashboard sessions, and login attempts (design §6.7, §16.1)."""

from datetime import datetime

from sqlalchemy import (
    TIMESTAMP,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Table,
    Text,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IdPk


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('admin','rep')", name="role"),)

    id: Mapped[IdPk]
    email: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    role: Mapped[str]
    password_hash: Mapped[str]
    active: Mapped[bool] = mapped_column(server_default=true())
    created_at: Mapped[CreatedAt]
    last_login_at: Mapped[datetime | None]


class Session(Base):
    __tablename__ = "sessions"

    token_hash: Mapped[bytes] = mapped_column(primary_key=True)  # SHA-256 of the cookie
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    csrf_token: Mapped[str]
    expires_at: Mapped[datetime]
    created_at: Mapped[CreatedAt]


# No primary key in the design, so a plain table, not a mapped class. key = email or IP.
login_attempts = Table(
    "login_attempts",
    Base.metadata,
    Column("key", Text, nullable=False),
    Column("at", TIMESTAMP(timezone=True), nullable=False, server_default=func.now()),
    # The login rate limit counts recent rows per key (design §16.1, §24).
    Index("login_attempts_key_at", "key", "at"),
)
