"""Files that admins attach to predefined messages, and Meta's copies (design §27.1)."""

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Integer, LargeBinary
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, IdPk

MAX_BYTES = 25 * 1024 * 1024  # Meta's limit for a saved attachment


class MediaFile(Base):
    __tablename__ = "media_files"
    __table_args__ = (
        CheckConstraint("kind IN ('image','video','audio')", name="kind"),
        CheckConstraint(f"size_bytes BETWEEN 1 AND {MAX_BYTES}", name="size_bytes"),
    )

    id: Mapped[IdPk]
    sha256: Mapped[str] = mapped_column(unique=True)  # stored once, whatever uses it
    kind: Mapped[str]  # image, video, audio (Meta's attachment type)
    content_type: Mapped[str]
    size_bytes: Mapped[int] = mapped_column(Integer)
    original_name: Mapped[str]  # shown to staff, never sent to Meta
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)  # loaded only when asked
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[CreatedAt]


class PageMedia(Base):
    """Meta's saved copy of a file for one Page. Meta keeps it 90 days."""

    __tablename__ = "page_media"

    page_id: Mapped[str] = mapped_column(ForeignKey("pages.id"), primary_key=True)
    media_id: Mapped[int] = mapped_column(ForeignKey("media_files.id"), primary_key=True)
    attachment_id: Mapped[str]
    uploaded_at: Mapped[datetime]
