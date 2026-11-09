"""Silent handoff to staff and its resolution (design §13.1, §13.2, HND-01, HND-02).

Nothing here sends anything to the customer.
"""

from sqlalchemy import any_, case, func, literal, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models.conversations import Conversation
from app.db.models.decisions import Decision, OutboundMessage
from app.db.models.handoffs import Handoff
from app.db.models.system import AuditLog
from app.handoff.labels import set_label
from app.jobs.claims import cancel_jobs

HUMAN_NEEDED = "HUMAN_NEEDED"
ATTACHMENT_REASONS = frozenset({"IMAGE", "VOICE", "UNSUPPORTED_ATTACHMENT"})


def open_handoff(session: Session, conv: Conversation, reason: str) -> int:
    """Hand the conversation to staff and return the open handoff's id.

    Call inside the transaction that holds the conversation lock (app.jobs.locks). A second
    call while a handoff is open adds the reason to that handoff.
    """
    conv.ownership = "human"
    if reason in ATTACHMENT_REASONS:
        conv.pending_attachment = False
    session.execute(
        update(Decision)
        .where(
            Decision.conversation_id == conv.id,
            Decision.status.in_(("awaiting_model", "selected")),
        )
        .values(status="cancelled")
        .execution_options(synchronize_session=False)
    )
    session.execute(
        update(OutboundMessage)
        .where(
            OutboundMessage.conversation_id == conv.id,
            OutboundMessage.status.in_(("queued", "authorized")),
        )
        .values(status="cancelled")
        .execution_options(synchronize_session=False)
    )
    cancel_jobs(session, conv.id, ("decide", "send"))

    statement = insert(Handoff).values(
        conversation_id=conv.id, status="open", primary_reason=reason, reasons=[reason]
    )
    statement = statement.on_conflict_do_update(
        index_elements=[Handoff.conversation_id],
        # A literal, not a parameter: a prepared statement could not match the partial index.
        index_where=text("status = 'open'"),
        set_={
            "reasons": case(
                (literal(reason) == any_(Handoff.reasons), Handoff.reasons),
                else_=func.array_append(Handoff.reasons, reason),
            )
        },
    ).returning(Handoff.id)
    handoff_id = session.scalar(statement)

    set_label(session, conv.id, HUMAN_NEEDED, True)
    _audit(session, None, "handoff_open", handoff_id, {"reason": reason})
    return handoff_id


def resolve_handoff(session: Session, handoff_id: int, user_id: int, return_to_bot: bool) -> bool:
    """Resolve an open handoff. Returns False if it was not open.

    return_to_bot gives the conversation back to the bot for messages after now only, so the
    backlog never gets a reply (HND-02). Otherwise automation stays paused for this contact.
    """
    resolution = "returned_to_bot" if return_to_bot else "resolved_paused"
    conversation_id = session.scalar(
        update(Handoff)
        .where(Handoff.id == handoff_id, Handoff.status == "open")
        .values(
            status="resolved", resolved_at=func.now(), resolved_by=user_id, resolution=resolution
        )
        .returning(Handoff.conversation_id)
    )
    if conversation_id is None:
        return False
    if return_to_bot:
        session.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(ownership="bot", bot_resume_after=func.now())
            .execution_options(synchronize_session=False)
        )
    set_label(session, conversation_id, HUMAN_NEEDED, False)
    _audit(session, user_id, "handoff_resolve", handoff_id, {"resolution": resolution})
    return True


def _audit(session: Session, actor_id: int | None, action: str, handoff_id: int, details) -> None:
    session.add(
        AuditLog(
            actor_id=actor_id,
            action=action,
            target_type="handoff",
            target_id=str(handoff_id),
            details=details,
        )
    )
