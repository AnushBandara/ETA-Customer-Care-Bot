"""Meta's saved copies of message files (design §27.3, MSG-08).

A file is uploaded to a Page once and reused until it is REUPLOAD_AFTER old; Meta keeps a
saved copy 90 days. Uploads run outside any transaction or lock: the send handler calls
`ensure` before authorizing, and a `media_upload` job warms a message's files when it is
enabled or saved while enabled, so the first reply does not wait.
"""

import logging
from datetime import date, timedelta

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, undefer

from app.db.models.jobs import Job
from app.db.models.media import MediaFile, PageMedia
from app.db.models.messages import Message, MessageVersion
from app.db.session import transaction
from app.fbweb import uses_graph
from app.jobs.claims import complete, create_job, retry_later
from app.jobs.tasks import HANDLERS, backoff, publish_after_commit
from app.messages.media import all_files
from app.meta import errors
from app.meta import graph as meta_graph
from app.meta.tokens import TokenKeyError

log = logging.getLogger(__name__)

REUPLOAD_AFTER = timedelta(days=80)
EXTENSIONS = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif",
              "video/mp4": ".mp4", "audio/mpeg": ".mp3", "audio/mp4": ".m4a"}  # fmt: skip
QUEUE = "profile"  # ponytail: shares worker-bg's Meta queue; give it its own if uploads pile up
UPLOAD_ATTEMPTS = 5


class UploadFailed(Exception):
    def __init__(self, outcome: errors.Outcome):
        super().__init__(outcome.reason)
        self.outcome = outcome


def fresh(session: Session, page_id: str, media_ids: list[int]) -> dict[int, str]:
    """The usable saved copies among these files: media id -> attachment id."""
    if not media_ids:
        return {}
    rows = session.execute(
        select(PageMedia.media_id, PageMedia.attachment_id).where(
            PageMedia.page_id == page_id,
            PageMedia.media_id.in_(media_ids),
            PageMedia.uploaded_at > func.now() - REUPLOAD_AFTER,
        )
    ).all()
    return dict(rows)


def ensure(page_id: str, media_ids: list[int]) -> dict[int, str]:
    """Upload any of these files the Page has no usable copy of. Raises UploadFailed."""
    with transaction() as session:
        have = fresh(session, page_id, media_ids)
    if not uses_graph(page_id):
        # Telegram uploads with the first send (§32.6); the browser attaches the file (§33).
        return have
    for media_id in media_ids:
        if media_id not in have:
            have[media_id] = upload(page_id, media_id)
    return have


def upload(page_id: str, media_id: int) -> str:
    with transaction() as session:
        row = session.scalar(
            select(MediaFile).options(undefer(MediaFile.content)).where(MediaFile.id == media_id)
        )
        if row is None:
            raise UploadFailed(errors.Outcome(errors.PERMANENT, "media_missing"))
        kind, content_type, data = row.kind, row.content_type, row.content
    name = f"file{media_id}{EXTENSIONS.get(content_type, '')}"  # the admin's name stays here
    try:
        client = meta_graph.graph(page_id)
    except TokenKeyError as exc:  # an admin must fix the key (§26.2)
        raise UploadFailed(errors.Outcome(errors.AUTH, "token_key")) from exc
    except Exception as exc:  # the token could not be loaded; nothing was sent
        reason = f"graph_setup:{type(exc).__name__}"
        raise UploadFailed(errors.Outcome(errors.RETRYABLE, reason)) from exc
    try:
        response = client.upload_attachment(kind, name, content_type, bytes(data))
    except httpx.HTTPError as exc:
        raise UploadFailed(errors.classify(exc)) from exc
    outcome = errors.classify(response)
    attachment_id = None
    if outcome.kind == errors.OK:
        try:
            attachment_id = response.json().get("attachment_id")
        except (ValueError, AttributeError):
            attachment_id = None
    if not attachment_id:  # an upload is never sent to a customer: retrying is safe
        if outcome.kind in (errors.OK, errors.UNCERTAIN):
            outcome = errors.Outcome(errors.RETRYABLE, outcome.reason, outcome.code)
        raise UploadFailed(outcome)
    save(page_id, media_id, str(attachment_id))
    log.info("uploaded media %s to page %s", media_id, page_id)
    return str(attachment_id)


def save(page_id: str, media_id: int, attachment_id: str) -> None:
    """Keep the Page's copy of a file: Meta's attachment id, or Telegram's file_id."""
    with transaction() as session:
        statement = insert(PageMedia).values(
            page_id=page_id, media_id=media_id, attachment_id=attachment_id,
            uploaded_at=func.now(),
        )  # fmt: skip
        session.execute(
            statement.on_conflict_do_update(
                index_elements=["page_id", "media_id"],
                set_={
                    "attachment_id": statement.excluded.attachment_id,
                    "uploaded_at": statement.excluded.uploaded_at,
                },
            )  # fmt: skip
        )


def forget(session: Session, page_id: str, media_id: int) -> None:
    """Meta refused the saved copy: the next send uploads the file again."""
    session.execute(
        delete(PageMedia).where(PageMedia.page_id == page_id, PageMedia.media_id == media_id)
    )


def warm(session: Session, message: Message) -> None:
    """Queue an upload of an enabled message's files to its Page (in the caller's
    transaction; the job is published after commit)."""
    version = session.get(MessageVersion, message.current_version_id or 0)
    if message.status != "enabled" or version is None or not all_files(version.variants):
        return
    if not uses_graph(message.page_id):
        return  # nothing to warm: no copy at Meta for Telegram or browser Pages
    # The day is in the key, so enabling the same version again on a later day warms again.
    key = f"media:{message.id}:{version.id}:{date.today().isoformat()}"
    job_id = create_job(session, "media_upload", QUEUE, key, ref_id=message.id)
    if job_id is not None:
        publish_after_commit(session, job_id, QUEUE)


def handle_media_upload(job: Job) -> None:
    with transaction() as session:
        message = session.get(Message, job.ref_id)
        version = session.get(MessageVersion, message.current_version_id or 0) if message else None
        page_id = message.page_id if message else None
        ids = all_files(version.variants) if version is not None else []
    try:
        if message is not None and ids:
            ensure(page_id, ids)
    except UploadFailed as failed:
        with transaction() as session:
            if job.attempts < UPLOAD_ATTEMPTS and failed.outcome.kind == errors.RETRYABLE:
                retry_later(session, job, backoff(job.attempts), failed.outcome.reason)
                return
            complete(session, job)  # the send handler tries again when a reply needs it
        log.warning("media upload for message %s: %s", job.ref_id, failed.outcome.reason)
        return
    with transaction() as session:
        complete(session, job)


HANDLERS["media_upload"] = handle_media_upload
