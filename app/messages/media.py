"""Files in messages: checks and storage (design §27.2, MSG-CAT-04).

The type comes from the file's first bytes, never its name, so a renamed page or script
cannot pass as a picture. Each file is stored once, keyed by its SHA-256.
"""

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.media import MAX_BYTES, MediaFile

MAX_FILES = 3  # per language variant
ALLOWED = "JPEG, PNG, GIF, MP4, MP3, or M4A"


@dataclass(frozen=True)
class FileType:
    kind: str  # Meta's attachment type: image, video, audio
    content_type: str


JPEG = FileType("image", "image/jpeg")
PNG = FileType("image", "image/png")
GIF = FileType("image", "image/gif")
MP4 = FileType("video", "video/mp4")
M4A = FileType("audio", "audio/mp4")
MP3 = FileType("audio", "audio/mpeg")
AUDIO_BRANDS = (b"M4A ", b"M4B ")
# MP4 video brands. Other `ftyp` files (HEIC and AVIF photos, QuickTime) are refused.
VIDEO_BRANDS = (b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1",
                b"M4V ", b"mmp4", b"dash")  # fmt: skip


class BadFile(ValueError):
    pass


def sniff(data: bytes) -> FileType | None:
    """The file's type from its first bytes, or None if it is not one we send."""
    if data.startswith(b"\xff\xd8\xff"):
        return JPEG
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG
    if data.startswith((b"GIF87a", b"GIF89a")):
        return GIF
    if data[4:8] == b"ftyp":
        brand = data[8:12]
        return M4A if brand in AUDIO_BRANDS else MP4 if brand in VIDEO_BRANDS else None
    if data.startswith(b"ID3"):
        return MP3
    # An MP3 without a tag starts with an MPEG audio frame: 11 sync bits, then layer III.
    if len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0 and data[1] & 0x06 == 0x02:
        return MP3
    return None


def check(name: str, data: bytes) -> FileType:
    """The file's type, or BadFile with a plain-language reason."""
    if not data:
        raise BadFile(f"{name}: the file is empty")
    if len(data) > MAX_BYTES:
        raise BadFile(f"{name}: over {MAX_BYTES // (1024 * 1024)} MB")
    found = sniff(data)
    if found is None:
        raise BadFile(f"{name}: not a {ALLOWED} file")
    return found


def store(session: Session, name: str, data: bytes, user_id: int) -> MediaFile:
    """Check the file and store it, or return the row that already holds the same bytes."""
    found = check(name, data)
    digest = hashlib.sha256(data).hexdigest()
    existing = session.scalar(select(MediaFile).where(MediaFile.sha256 == digest))
    if existing is not None:
        return existing
    row = MediaFile(
        sha256=digest, kind=found.kind, content_type=found.content_type, size_bytes=len(data),
        original_name=(name or "").strip()[:200] or "file", content=data, uploaded_by=user_id,
    )  # fmt: skip
    session.add(row)
    session.flush()
    return row


def files_of(variant: Any) -> list[int]:
    """The media ids of one stored variant, in order."""
    files = variant.get("files") if isinstance(variant, Mapping) else None
    return list(files) if isinstance(files, list) else []


def all_files(variants: Any) -> list[int]:
    """Every media id the variants use, without duplicates."""
    if not isinstance(variants, Mapping):
        return []
    return list(dict.fromkeys(i for v in variants.values() for i in files_of(v)))


def sent_files(outbounds: Iterable[Any]) -> list[int]:
    """The media ids in these replies' bubbles (outbound_messages.parts)."""
    return list(dict.fromkeys(
        p["media_id"] for o in outbounds for p in (getattr(o, "parts", None) or [])
        if isinstance(p, Mapping) and p.get("type") == "file"
    ))  # fmt: skip


def known(session: Session, ids: Iterable[int]) -> dict[int, MediaFile]:
    """The stored files among these ids."""
    ids = list(ids)
    if not ids:
        return {}
    return {row.id: row for row in session.scalars(select(MediaFile).where(MediaFile.id.in_(ids)))}
