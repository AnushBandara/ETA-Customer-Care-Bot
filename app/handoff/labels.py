"""Desired Meta label state for a contact (design §13.3, LBL-01, LBL-02).

This only records what a label should be and queues a `label_sync` job. The Graph call and
the observed state are S10's sync handler.
"""

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models.handoffs import ContactLabel, LabelDefinition
from app.jobs.claims import create_job
from app.jobs.tasks import publish_after_commit

LABEL_QUEUE = "labels"


def set_label(session: Session, conversation_id: int, key: str, desired: bool) -> int | None:
    """Set the desired value of one label and queue a sync. Returns the new job id.

    Returns None, and changes nothing, when the label is unknown, disabled, or not mapped to a
    Page label yet (S10 surfaces unmapped labels), or when it already has this desired value.
    Each change raises `desired_seq`, so the sync can never apply an older value over a newer
    one (LBL-02).
    """
    usable = session.scalar(
        select(LabelDefinition.key).where(
            LabelDefinition.key == key,
            LabelDefinition.enabled,
            LabelDefinition.graph_label_id.is_not(None),
        )
    )
    if usable is None:
        return None
    statement = insert(ContactLabel).values(
        conversation_id=conversation_id,
        label_key=key,
        desired=desired,
        desired_seq=1,
        sync_status="pending",
    )
    statement = statement.on_conflict_do_update(
        index_elements=[ContactLabel.conversation_id, ContactLabel.label_key],
        set_={
            "desired": statement.excluded.desired,
            "desired_seq": ContactLabel.desired_seq + 1,
            "sync_status": "pending",
            "updated_at": func.now(),
        },
        where=ContactLabel.desired != statement.excluded.desired,
    ).returning(ContactLabel.desired_seq)
    seq = session.scalar(statement)
    if seq is None:
        return None  # already this value
    job_id = create_job(
        session, "label_sync", LABEL_QUEUE, f"label:{conversation_id}:{key}:{seq}", conversation_id
    )
    if job_id is not None:
        publish_after_commit(session, job_id, LABEL_QUEUE)
    return job_id
