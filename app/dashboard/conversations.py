"""Conversations: search and one conversation's full timeline (requirements §7, HND-02,
LBL-02). Staff record verified milestones and can ask for the customer's name again. Admins
can delete a customer's data (design §18)."""

from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased

from app.dashboard.auth import Admin, Rep
from app.dashboard.common import audit, back, now, page, page_names, scope_ids
from app.dashboard.queue import MESSAGING_WINDOW
from app.db.models.conversations import Conversation, Event
from app.db.models.decisions import Decision, OutboundMessage
from app.db.models.handoffs import ContactLabel, Handoff, LabelDefinition, Milestone
from app.db.models.messages import Message, MessageVersion
from app.db.models.users import User
from app.db.session import transaction
from app.fbweb import is_fbweb_page, uses_graph
from app.handoff.handoff import return_paused
from app.handoff.labels import set_label
from app.jobs.claims import create_job
from app.jobs.locks import conversation_lock
from app.jobs.tasks import publish_after_commit
from app.messages import media
from app.ops.purge import forget
from app.telegram.parse import is_telegram_page

LIST_LIMIT = 50
MAX_EVIDENCE = 500

router = APIRouter()


def search(session, q: str, pages: list[str] | None = None) -> list[Conversation]:
    """By reference (`123`, `#123`, or `C123`) or by first name; newest activity first. Only
    the given Pages (None: every Page)."""
    query = select(Conversation).order_by(
        Conversation.last_inbound_at.desc().nulls_last(), Conversation.id.desc()
    )
    if pages is not None:
        query = query.where(Conversation.page_id.in_(pages))
    q = q.strip()
    if q:
        number = q.lstrip("#Cc")
        if number.isdigit():
            query = query.where(Conversation.id == int(number))
        else:
            pattern = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            query = query.where(Conversation.first_name.ilike(f"%{pattern}%", escape="\\"))
    return list(session.scalars(query.limit(LIST_LIMIT)))


def milestone_kinds(session) -> list[str]:
    """Milestones staff may record: enabled labels that the system does not set itself.
    CONVERTED stays disabled until its definition is approved (LBL-01)."""
    return session.scalars(
        select(LabelDefinition.key)
        .where(LabelDefinition.enabled, LabelDefinition.system_managed.is_(False))
        .order_by(LabelDefinition.key)
    ).all()


def timeline(session, conv: Conversation) -> list[dict]:
    """Everything known about the conversation, oldest first."""
    items = []
    for e in session.scalars(select(Event).where(Event.conversation_id == conv.id)):
        if e.kind == "echo_bot":
            continue  # shown as the bot reply it confirms
        items.append({"at": e.meta_ts, "type": "event", "e": e})
    decisions = session.execute(
        select(Decision, Message.key)
        .outerjoin(Message, Message.id == Decision.message_id)
        .where(Decision.conversation_id == conv.id)
    ).all()
    for d, key in decisions:
        items.append({"at": d.created_at, "type": "decision", "d": d, "key": key})
    outbound = session.execute(
        select(OutboundMessage, Message.key, MessageVersion.version, Decision.created_at)
        .join(Message, Message.id == OutboundMessage.message_id)
        .join(Decision, Decision.id == OutboundMessage.decision_id)
        .outerjoin(MessageVersion, MessageVersion.id == OutboundMessage.message_version_id)
        .where(OutboundMessage.conversation_id == conv.id)
    ).all()
    for o, key, version, decided in outbound:
        at = o.accepted_at or o.dispatched_at or decided
        items.append({"at": at, "type": "reply", "o": o, "key": key, "version": version})
    resolver = aliased(User)
    handoffs = session.execute(
        select(Handoff, resolver.name)
        .outerjoin(resolver, resolver.id == Handoff.resolved_by)
        .where(Handoff.conversation_id == conv.id)
    ).all()
    for h, by in handoffs:
        items.append({"at": h.opened_at, "type": "handoff", "h": h})
        if h.resolved_at:
            items.append({"at": h.resolved_at, "type": "resolved", "h": h, "by": by})
    milestones = session.execute(
        select(Milestone, User.name)
        .outerjoin(User, User.id == Milestone.recorded_by)
        .where(Milestone.conversation_id == conv.id)
    ).all()
    for m, by in milestones:
        items.append({"at": m.recorded_at, "type": "milestone", "m": m, "by": by})
    items.sort(key=lambda item: item["at"])
    return items


@router.get("/conversations", response_class=HTMLResponse)
def conversations_page(request: Request, staff: Rep, q: str = ""):
    with transaction() as session:
        found = search(session, q, scope_ids(session, request))
        names = page_names(session)
    return page(request, "conversations.html", staff, conversations=found, q=q, names=names)


@router.get("/conversations/{conversation_id}", response_class=HTMLResponse)
def conversation_page(request: Request, conversation_id: int, staff: Rep):
    with transaction() as session:
        conv = session.get(Conversation, conversation_id)
        if conv is None:
            raise HTTPException(404, "No such conversation.")
        current = now(session)
        handoff = session.scalars(
            select(Handoff).where(Handoff.conversation_id == conv.id, Handoff.status == "open")
        ).one_or_none()
        labels = session.execute(
            select(ContactLabel, LabelDefinition.page_label_name)
            .join(LabelDefinition, LabelDefinition.key == ContactLabel.label_key)
            .where(ContactLabel.conversation_id == conv.id)
            .order_by(ContactLabel.label_key)
        ).all()
        window = conv.last_inbound_at + MESSAGING_WINDOW - current if conv.last_inbound_at else None
        items = timeline(session, conv)
        replies = [item["o"] for item in items if item.get("type") == "reply"]
        context = {
            "files": media.known(session, media.sent_files(replies)),
            "conv": conv, "handoff": handoff, "labels": labels, "window": window,
            "items": items, "kinds": milestone_kinds(session),
            "page_name": page_names(session).get(conv.page_id),
            "telegram": is_telegram_page(conv.page_id),
            "fbweb": is_fbweb_page(conv.page_id),
        }  # fmt: skip
    return page(request, "conversation.html", staff, **context)


@router.post("/conversations/{conversation_id}/milestones")
def record_milestone(
    conversation_id: int,
    staff: Rep,
    kind: Annotated[str, Form()] = "",
    evidence: Annotated[str, Form()] = "",
):
    """A verified milestone, counted once per contact (LBL-02). Sets the matching label."""
    evidence = evidence.strip()
    with transaction() as session:
        if kind not in milestone_kinds(session):
            raise HTTPException(400, "Choose a milestone.")
        if not evidence or len(evidence) > MAX_EVIDENCE:
            raise HTTPException(400, f"Describe the evidence in 1-{MAX_EVIDENCE} characters.")
        if session.get(Conversation, conversation_id) is None:
            raise HTTPException(404, "No such conversation.")
        conversation_lock(session, conversation_id, wait=True)
        added = session.scalar(
            insert(Milestone)
            .values(
                conversation_id=conversation_id, kind=kind, evidence=evidence,
                recorded_by=staff.id,
            )
            .on_conflict_do_nothing(index_elements=["conversation_id", "kind"])
            .returning(Milestone.kind)
        )  # fmt: skip
        if added:
            set_label(session, conversation_id, kind, True)
            audit(session, staff.id, "milestone_record", "conversation", conversation_id,
                  {"kind": kind})  # fmt: skip
    return back(None, f"/conversations/{conversation_id}")


@router.post("/conversations/{conversation_id}/return")
def return_to_bot(conversation_id: int, staff: Rep, next: Annotated[str, Form()] = ""):
    """Return a chat that staff resolved with the bot paused (HND-02)."""
    with transaction() as session:
        if session.get(Conversation, conversation_id) is None:
            raise HTTPException(404, "No such conversation.")
        if not return_paused(session, conversation_id, staff.id):
            raise HTTPException(409, "The bot already owns this chat, or a case is open. Reload.")
    return back(next, f"/conversations/{conversation_id}")


@router.post("/conversations/{conversation_id}/refresh-name")
def refresh_name(conversation_id: int, staff: Rep):
    """Ask Meta for the first name again, through the normal profile job (NAME-01)."""
    with transaction() as session:
        conv = session.get(Conversation, conversation_id)
        if conv is None:
            raise HTTPException(404, "No such conversation.")
        if not uses_graph(conv.page_id):
            raise HTTPException(400, "This channel gives the name with each message.")
        conv.first_name_at = None  # due now; a failed lookup still keeps the stored name
        stamp = int(now(session).timestamp())
        key = f"profile:{conversation_id}:staff:{stamp}"
        job_id = create_job(session, "profile_fetch", "profile", key, conversation_id)
        if job_id is not None:
            publish_after_commit(session, job_id, "profile")
        audit(session, staff.id, "name_refresh", "conversation", conversation_id)
    return back(None, f"/conversations/{conversation_id}")


@router.post("/conversations/{conversation_id}/delete-data")
def delete_customer_data(conversation_id: int, staff: Admin, confirm: Annotated[str, Form()] = ""):
    """Null the customer's name, message texts, reply texts, and referral details. Rows,
    counts, and ids stay (design §18)."""
    if confirm != "yes":
        raise HTTPException(400, "Tick the box to confirm the deletion.")
    with transaction() as session:
        if session.get(Conversation, conversation_id) is None:
            raise HTTPException(404, "No such conversation.")
        conversation_lock(session, conversation_id, wait=True)
        counts = forget(session, conversation_id=conversation_id)
        audit(session, staff.id, "customer_data_delete", "conversation", conversation_id, counts)
    return back(None, f"/conversations/{conversation_id}")
