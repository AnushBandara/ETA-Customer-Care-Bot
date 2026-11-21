"""Review queue: every sent automated reply, oldest open first (REV-01, REV-02). Reviewing
never delays a send. A wrong reply can be handed to staff in one action."""

from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select, text

from app.dashboard.auth import Rep
from app.dashboard.common import back, now, page, page_names, scope_ids
from app.db.models.conversations import Event
from app.db.models.decisions import Decision, OutboundMessage, ReviewItem
from app.db.models.messages import Message, MessageVersion
from app.db.session import transaction
from app.messages import media
from app.pages import language_codes
from app.review.review import VERDICTS, ReviewError, handoff_from_review, record_verdict

LIST_LIMIT = 50
CONTEXT_TURNS = 3
PATHS = ("payload", "rule", "model")
MAX_NOTE = 1000

router = APIRouter()


def review_items(session, status="open", message="", language="", path="", verdict="",
                 pages: list[str] | None = None):  # fmt: skip
    query = (
        select(ReviewItem, OutboundMessage, Decision, Message.key, MessageVersion.version, Event)
        .join(OutboundMessage, OutboundMessage.id == ReviewItem.outbound_id)
        .join(Decision, Decision.id == OutboundMessage.decision_id)
        .join(Message, Message.id == OutboundMessage.message_id)
        .join(Event, Event.id == Decision.trigger_event_id)
        .outerjoin(MessageVersion, MessageVersion.id == OutboundMessage.message_version_id)
        .where(ReviewItem.status == ("done" if status == "done" else "open"))
    )
    if pages is not None:  # the header's Page choice (§26.7)
        query = query.where(Message.page_id.in_(pages))
    if message:
        query = query.where(Message.key == message)
    if language:
        query = query.where(OutboundMessage.language == language)
    if path:
        query = query.where(Decision.path == path)
    if verdict:
        query = query.where(ReviewItem.verdict == verdict)
    if status == "done":
        query = query.order_by(ReviewItem.reviewed_at.desc(), ReviewItem.id.desc())
    else:
        query = query.order_by(ReviewItem.created_at, ReviewItem.id)
    rows = session.execute(query.limit(LIST_LIMIT)).all()
    context = earlier_turns(session, [(row[0].id, row[5]) for row in rows])
    names = page_names(session)
    return [
        {
            "item": item, "out": out, "decision": decision, "key": key, "version": version,
            "event": event, "context": context.get(item.id, []), "page": names.get(event.page_id),
        }
        for item, out, decision, key, version, event in rows
    ]  # fmt: skip


# The customer's last few text messages before each listed turn, in one query.
EARLIER = text(
    """
    SELECT t.review_id, x.text FROM unnest(CAST(:reviews AS bigint[]),
        CAST(:conversations AS bigint[]), CAST(:times AS timestamptz[]))
        AS t(review_id, conversation_id, meta_ts)
    CROSS JOIN LATERAL (
        SELECT e.text, e.meta_ts FROM events e
        WHERE e.conversation_id = t.conversation_id AND e.direction = 'in'
          AND e.kind = 'text' AND e.meta_ts < t.meta_ts
        ORDER BY e.meta_ts DESC LIMIT :turns
    ) x
    ORDER BY t.review_id, x.meta_ts
    """
)


def earlier_turns(session, turns: list[tuple[int, Event]]) -> dict[int, list[str]]:
    if not turns:
        return {}
    params = {
        "reviews": [review_id for review_id, _ in turns],
        "conversations": [event.conversation_id for _, event in turns],
        "times": [event.meta_ts for _, event in turns],
        "turns": CONTEXT_TURNS,
    }
    context: dict[int, list[str]] = {}
    for review_id, earlier in session.execute(EARLIER, params):
        context.setdefault(review_id, []).append(earlier)
    return context


def backlog(session) -> tuple[int, object]:
    count, oldest = session.execute(
        select(func.count(), func.min(ReviewItem.created_at)).where(ReviewItem.status == "open")
    ).one()
    return count, (now(session) - oldest) if oldest else None


@router.get("/reviews", response_class=HTMLResponse)
def reviews_page(request: Request, staff: Rep, status: str = "open", message: str = "",
                 language: str = "", path: str = "", verdict: str = ""):  # fmt: skip
    with transaction() as session:
        pages = scope_ids(session, request)
        items = review_items(session, status, message, language, path, verdict, pages)
        open_count, oldest = backlog(session)
        keys = session.scalars(select(Message.key).distinct().order_by(Message.key)).all()
        languages = language_codes(session)
        files = media.known(session, media.sent_files(row["out"] for row in items))
    filters = {"status": status, "message": message, "language": language, "path": path,
               "verdict": verdict}  # fmt: skip
    return page(request, "reviews.html", staff, items=items, open_count=open_count,
                oldest=oldest, keys=keys, languages=languages, paths=PATHS,
                verdicts=VERDICTS, filters=filters, query=request.url.query,
                files=files)  # fmt: skip


@router.post("/reviews/{review_id}/verdict")
def verdict(
    review_id: int,
    staff: Rep,
    verdict: Annotated[str, Form()] = "",
    note: Annotated[str, Form()] = "",
    next: Annotated[str, Form()] = "",
):
    if len(note) > MAX_NOTE:
        raise HTTPException(400, f"Notes can have at most {MAX_NOTE} characters.")
    try:
        with transaction() as session:
            record_verdict(session, review_id, verdict, staff.id, note)
    except ReviewError as exc:
        raise HTTPException(400, str(exc)) from exc
    return back(next, "/reviews")


@router.post("/reviews/{review_id}/handoff")
def handoff(review_id: int, staff: Rep, next: Annotated[str, Form()] = ""):
    try:
        with transaction() as session:
            handoff_from_review(session, review_id, staff.id)
    except ReviewError as exc:
        raise HTTPException(400, str(exc)) from exc
    return back(next, "/reviews")
