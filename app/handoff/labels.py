"""Meta contact labels: desired state and its sync (design §13.3, LBL-01, LBL-02).

`set_label` records what a label should be and queues a `label_sync` job. The handler then
applies the latest desired value with one Graph call. `observed_seq` only grows, so a
delayed add can never undo a later remove. Only labels in `label_definitions` are touched,
so staff's own labels stay. A label failure never changes the handoff (LBL-02).
"""

import logging
import time

import httpx
from sqlalchemy import case, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models.conversations import Conversation
from app.db.models.handoffs import ContactLabel, LabelDefinition
from app.db.models.jobs import Job
from app.db.models.pages import PageLabel
from app.db.session import transaction
from app.jobs.celery_app import app
from app.jobs.claims import complete, create_job, retry_later
from app.jobs.tasks import HANDLERS, publish_after_commit
from app.meta import errors
from app.meta import graph as meta_graph

log = logging.getLogger(__name__)

LABEL_QUEUE = "labels"
MAX_RETRY_DELAY = 3600.0  # transient errors back off up to an hour (design §13.3)
RECONCILE_BATCH = 500


def set_label(session: Session, conversation_id: int, key: str, desired: bool) -> int | None:
    """Set the desired value of one label and queue a sync. Returns the new job id.

    Returns None, and changes nothing, when the label is unknown, disabled, or not mapped to a
    Page label yet (S10 surfaces unmapped labels), when it already has this desired value, or
    when removing a label that was never set.
    Each change raises `desired_seq`, so the sync can never apply an older value over a newer
    one (LBL-02).
    """
    usable = session.scalar(
        select(LabelDefinition.key)
        .join(PageLabel, PageLabel.label_key == LabelDefinition.key)
        .join(Conversation, Conversation.page_id == PageLabel.page_id)
        .where(
            LabelDefinition.key == key,
            LabelDefinition.enabled,
            Conversation.id == conversation_id,
        )
    )  # mapped on the conversation's Page (LBL-01)
    if usable is None:
        return None
    if desired:
        seq = session.scalar(_add(conversation_id, key))
    else:
        # Only a label we set can be removed. Without a row there is nothing to sync.
        seq = session.scalar(
            update(ContactLabel)
            .where(
                ContactLabel.conversation_id == conversation_id,
                ContactLabel.label_key == key,
                ContactLabel.desired,
            )
            .values(desired=False, desired_seq=ContactLabel.desired_seq + 1, sync_status="pending")
            .returning(ContactLabel.desired_seq)
        )
    if seq is None:
        return None  # already this value
    job_id = create_job(
        session, "label_sync", LABEL_QUEUE, f"label:{conversation_id}:{key}:{seq}", conversation_id
    )
    if job_id is not None:
        publish_after_commit(session, job_id, LABEL_QUEUE)
    return job_id


def _add(conversation_id: int, key: str):
    statement = insert(ContactLabel).values(
        conversation_id=conversation_id,
        label_key=key,
        desired=True,
        desired_seq=1,
        sync_status="pending",
    )
    return statement.on_conflict_do_update(
        index_elements=[ContactLabel.conversation_id, ContactLabel.label_key],
        set_={
            "desired": True,
            "desired_seq": ContactLabel.desired_seq + 1,
            "sync_status": "pending",
            "updated_at": func.now(),
        },
        where=~ContactLabel.desired,
    ).returning(ContactLabel.desired_seq)


def label_key(job: Job) -> str:
    """Jobs are keyed `label:<conversation>:<label key>:<seq>[:<suffix>]`."""
    return job.idempotency_key.split(":")[2]


def handle_label_sync(job: Job) -> None:
    key = label_key(job)
    with transaction() as session:
        row = session.execute(
            select(
                ContactLabel.desired,
                ContactLabel.desired_seq,
                ContactLabel.observed_seq,
                ContactLabel.attempts,
                PageLabel.graph_label_id,
                LabelDefinition.enabled,
                Conversation.psid,
                Conversation.page_id,
            )
            .join(LabelDefinition, LabelDefinition.key == ContactLabel.label_key)
            .join(Conversation, Conversation.id == ContactLabel.conversation_id)
            .outerjoin(
                PageLabel,
                (PageLabel.page_id == Conversation.page_id)
                & (PageLabel.label_key == ContactLabel.label_key),
            )
            .where(
                ContactLabel.conversation_id == job.conversation_id,
                ContactLabel.label_key == key,
            )
        ).one_or_none()
        if (
            row is None
            or row.observed_seq == row.desired_seq
            or not (row.graph_label_id and row.enabled)
        ):
            complete(session, job)  # in sync, or a label we no longer manage
            return
    outcome = errors.classify(_apply(row.page_id, row.graph_label_id, row.psid, row.desired))
    seq = row.desired_seq
    # Every write is guarded: a job for an older change never overwrites a newer result.
    newer_not_applied = (
        ContactLabel.conversation_id == job.conversation_id,
        ContactLabel.label_key == key,
        or_(ContactLabel.observed_seq.is_(None), ContactLabel.observed_seq < seq),
    )
    with transaction() as session:
        if outcome.kind == errors.OK:
            applied = session.execute(
                update(ContactLabel)
                .where(*newer_not_applied)
                .values(
                    observed=row.desired,
                    observed_seq=seq,
                    attempts=0,
                    last_error=None,
                    sync_status=case((ContactLabel.desired_seq == seq, "synced"), else_="pending"),
                    updated_at=func.now(),
                )
            ).rowcount
            if not applied:
                # A newer change was applied while this call was in flight, and this call
                # may have reached Meta after it. Meta's state is unknown: sync it again.
                _resync(session, job.conversation_id, key)
            complete(session, job)
        elif outcome.kind in (errors.RETRYABLE, errors.UNCERTAIN):
            # Adding or removing a label twice is harmless, so any doubt means: try again.
            waiting = session.execute(
                update(ContactLabel)
                .where(*newer_not_applied)
                .values(
                    sync_status="failed_retrying",
                    attempts=ContactLabel.attempts + 1,
                    last_error=outcome.reason,
                    updated_at=func.now(),
                )
            ).rowcount
            if waiting:
                delay = min(2.0 ** (row.attempts + 1), MAX_RETRY_DELAY)
                retry_later(session, job, delay, outcome.reason, counts=False)
            else:
                complete(session, job)  # a newer change already reached Meta
        else:
            session.execute(
                update(ContactLabel)
                .where(*newer_not_applied)
                .values(
                    sync_status=_failed_status(outcome),
                    last_error=f"{outcome.reason} code={outcome.code}",
                    updated_at=func.now(),
                )
            )
            complete(session, job)
    log.info("label %s for conversation %s: %s", key, job.conversation_id, outcome.reason)


def _failed_status(outcome: errors.Outcome) -> str:
    """`failed` when only this contact is affected (blocked or deleted the Page, a policy);
    otherwise `failed_permission`, which needs an admin (token, permission, unknown label)."""
    if outcome.reason == "recipient_unavailable" or outcome.reason.startswith("policy_"):
        return "failed"
    return "failed_permission"


def _resync(session: Session, conversation_id: int, key: str) -> None:
    seq = session.scalar(
        update(ContactLabel)
        .where(ContactLabel.conversation_id == conversation_id, ContactLabel.label_key == key)
        .values(observed=None, observed_seq=None, sync_status="pending", updated_at=func.now())
        .returning(ContactLabel.desired_seq)
    )
    job_key = f"label:{conversation_id}:{key}:{seq}:s{time.time_ns()}"
    job_id = create_job(session, "label_sync", LABEL_QUEUE, job_key, conversation_id)
    publish_after_commit(session, job_id, LABEL_QUEUE)


HANDLERS["label_sync"] = handle_label_sync


def _apply(
    page_id: str, graph_label_id: str, psid: str, desired: bool
) -> httpx.Response | Exception:
    client = meta_graph.graph(page_id)
    try:
        if desired:
            return client.add_label(graph_label_id, psid)
        return client.remove_label(graph_label_id, psid)
    except httpx.HTTPError as exc:
        return exc


@app.task(ignore_result=True)
def reconcile_labels() -> int:
    """Every 60 s (design §8.6): queue a sync for labels out of step with no live job, for
    example after a job failed or Redis lost its message."""
    live = exists().where(
        Job.kind == "label_sync",
        Job.status.in_(("pending", "claimed")),
        Job.conversation_id == ContactLabel.conversation_id,
        func.split_part(Job.idempotency_key, ":", 3) == ContactLabel.label_key,
    )
    with transaction() as session:
        rows = session.execute(
            select(ContactLabel.conversation_id, ContactLabel.label_key, ContactLabel.desired_seq)
            .join(LabelDefinition, LabelDefinition.key == ContactLabel.label_key)
            .join(Conversation, Conversation.id == ContactLabel.conversation_id)
            .join(
                PageLabel,
                (PageLabel.page_id == Conversation.page_id)
                & (PageLabel.label_key == ContactLabel.label_key),
            )  # only labels mapped on the conversation's Page
            .where(
                LabelDefinition.enabled,  # only labels we manage, or jobs would churn
                ContactLabel.sync_status.in_(("pending", "failed_retrying")),
                or_(
                    ContactLabel.observed_seq.is_(None),
                    ContactLabel.observed_seq < ContactLabel.desired_seq,
                ),
                ~live,
            )
            .limit(RECONCILE_BATCH)
        ).all()
        stamp = int(time.time())
        for conversation_id, key, seq in rows:
            job_key = f"label:{conversation_id}:{key}:{seq}:r{stamp}"
            job_id = create_job(session, "label_sync", LABEL_QUEUE, job_key, conversation_id)
            if job_id is not None:
                publish_after_commit(session, job_id, LABEL_QUEUE)
    return len(rows)
