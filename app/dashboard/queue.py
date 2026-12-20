"""Human queue: open handoffs, oldest first, with claim, resolve, and return (requirements §7,
HND-02). The list part refreshes every 10 s through HTMX (design §16.2)."""

from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import any_, func, literal, select
from sqlalchemy.orm import aliased

from app.dashboard.auth import Rep
from app.dashboard.common import back, now, page, page_names, scope_ids
from app.db.models.conversations import Conversation
from app.db.models.handoffs import Handoff
from app.db.models.users import User
from app.db.session import transaction
from app.fbweb import is_fbweb_page
from app.handoff.handoff import claim_handoff, resolve_handoff
from app.telegram.parse import is_telegram_page

MESSAGING_WINDOW = timedelta(hours=24)  # Meta's standard reply window
OWNERS = ("all", "me", "unclaimed")

router = APIRouter()


def open_handoffs(session, staff_id: int, reason: str = "", owner: str = "all",
                  pages: list[str] | None = None) -> list[dict]:  # fmt: skip
    """Open cases, oldest first, on the given Pages (None: every Page)."""
    assignee = aliased(User)
    names = page_names(session)
    query = (
        select(Handoff, Conversation, assignee.name)
        .join(Conversation, Conversation.id == Handoff.conversation_id)
        .outerjoin(assignee, assignee.id == Handoff.assignee_id)
        .where(Handoff.status == "open")
        .order_by(Handoff.opened_at, Handoff.id)
    )
    if reason:
        query = query.where(literal(reason) == any_(Handoff.reasons))
    if pages is not None:
        query = query.where(Conversation.page_id.in_(pages))
    if owner == "me":
        query = query.where(Handoff.assignee_id == staff_id)
    elif owner == "unclaimed":
        query = query.where(Handoff.assignee_id.is_(None))
    current = now(session)
    rows = []
    for handoff, conv, assignee_name in session.execute(query).all():
        window = None
        if conv.last_inbound_at is not None:
            window = conv.last_inbound_at + MESSAGING_WINDOW - current
        rows.append(
            {
                "id": handoff.id,
                "conversation_id": conv.id,
                "name": conv.first_name,
                "page": names.get(conv.page_id),
                "telegram": is_telegram_page(conv.page_id),
                "fbweb": is_fbweb_page(conv.page_id),
                "reason": handoff.primary_reason,
                "reasons": handoff.reasons,
                "assignee": assignee_name,
                "mine": handoff.assignee_id == staff_id,
                "age": current - handoff.opened_at,
                "window": window,
            }
        )
    return rows


def reasons_in_use(session) -> list[str]:
    return session.scalars(
        select(func.unnest(Handoff.reasons).label("reason"))
        .where(Handoff.status == "open")
        .distinct()
        .order_by("reason")
    ).all()


def paused_chats(session, pages: list[str] | None = None) -> list:
    """Staff-owned chats with no open case: resolved with the bot paused (HND-02). They stay
    silent until someone returns them, so the queue lists them."""
    open_case = select(Handoff.id).where(
        Handoff.conversation_id == Conversation.id, Handoff.status == "open"
    )
    query = select(Conversation).where(Conversation.ownership == "human", ~open_case.exists())
    if pages is not None:
        query = query.where(Conversation.page_id.in_(pages))
    return session.scalars(
        query.order_by(Conversation.last_inbound_at.desc().nulls_last()).limit(100)
    ).all()


@router.get("/queue", response_class=HTMLResponse)
def queue_page(
    request: Request, staff: Rep, reason: str = "", owner: str = "all", partial: int = 0
):
    owner = owner if owner in OWNERS else "all"
    with transaction() as session:
        pages = scope_ids(session, request)
        rows = open_handoffs(session, staff.id, reason, owner, pages)
        reasons = reasons_in_use(session)
        paused = paused_chats(session, pages)
    template = "queue_rows.html" if partial else "queue.html"
    return page(request, template, staff, rows=rows, reasons=reasons, reason=reason, paused=paused,
                owner=owner, owners=OWNERS, query=request.url.query)  # fmt: skip


def _act(handoff_id: int, staff_id: int, action: str) -> None:
    with transaction() as session:
        if action == "claim":
            done = claim_handoff(session, handoff_id, staff_id)
        else:
            done = resolve_handoff(session, handoff_id, staff_id, return_to_bot=action == "return")
    if not done:
        raise HTTPException(409, "Someone else has this case, or it is already resolved. Reload.")


@router.post("/handoffs/{handoff_id}/claim")
def claim(handoff_id: int, staff: Rep, next: Annotated[str, Form()] = ""):
    _act(handoff_id, staff.id, "claim")
    return back(next, "/queue")


@router.post("/handoffs/{handoff_id}/resolve")
def resolve(handoff_id: int, staff: Rep, next: Annotated[str, Form()] = ""):
    """Resolved, and automation stays paused for this contact."""
    _act(handoff_id, staff.id, "resolve")
    return back(next, "/queue")


@router.post("/handoffs/{handoff_id}/return")
def return_to_bot(handoff_id: int, staff: Rep, next: Annotated[str, Form()] = ""):
    """Resolved, and the bot answers new messages from now on (never the backlog)."""
    _act(handoff_id, staff.id, "return")
    return back(next, "/queue")
