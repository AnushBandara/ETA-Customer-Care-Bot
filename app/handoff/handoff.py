"""Silent handoff to staff and its resolution (design §13.1, §13.2, HND-01, HND-02).

Nothing here sends anything to the customer. Both functions run under the conversation lock,
so they never race each other or a decide or send handler (design §12.2).
"""

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.models.conversations import Conversation
from app.db.models.decisions import Decision, OutboundMessage
from app.db.models.handoffs import Handoff
from app.db.models.system import AuditLog
from app.fbweb import is_fbweb_page
from app.handoff.labels import set_label
from app.jobs.claims import cancel_jobs
from app.jobs.locks import conversation_lock, holds_conversation_lock

HUMAN_NEEDED = "HUMAN_NEEDED"
ATTACHMENT_REASONS = frozenset({"IMAGE", "VOICE", "UNSUPPORTED_ATTACHMENT"})


def open_handoff(session: Session, conv: Conversation, reason: str) -> int:
    """Hand the conversation to staff and return the open handoff's id.

    The caller's transaction must hold the conversation lock (app.jobs.locks). A second call
    while a handoff is open adds the reason to that handoff.
    """
    if not holds_conversation_lock(session, conv.id):
        raise RuntimeError("open_handoff needs the conversation lock")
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

    # The lock makes select-then-write safe. The one_open_handoff index is the backstop.
    handoff = session.scalars(
        select(Handoff).where(Handoff.conversation_id == conv.id, Handoff.status == "open")
    ).one_or_none()
    if handoff is None:
        handoff = Handoff(
            conversation_id=conv.id, status="open", primary_reason=reason, reasons=[reason]
        )
        session.add(handoff)
        session.flush()
        _audit(session, None, "handoff_open", handoff.id, {"reason": reason})
        if reason != "STAFF_TAKEOVER":  # staff in the chat already see it
            _browser_mark(session, conv, "mark_handoff")
    elif reason not in handoff.reasons:
        handoff.reasons = [*handoff.reasons, reason]
        _audit(session, None, "handoff_reason", handoff.id, {"reason": reason})
    # A no-op when already wanted. Also catches up a label that was mapped after opening.
    set_label(session, conv.id, HUMAN_NEEDED, True)
    return handoff.id


def claim_handoff(session: Session, handoff_id: int, user_id: int) -> bool:
    """Assign an open, unclaimed handoff to this staff member. Returns False if it is not
    open or someone else has it, so a stale page never takes over a colleague's case.

    The first claim time is kept, so wait times measure how long the customer waited.
    """
    claimed = session.scalar(
        update(Handoff)
        .where(
            Handoff.id == handoff_id,
            Handoff.status == "open",
            (Handoff.assignee_id.is_(None)) | (Handoff.assignee_id == user_id),
        )
        .values(assignee_id=user_id, claimed_at=func.coalesce(Handoff.claimed_at, func.now()))
        .returning(Handoff.id)
    )
    if claimed is None:
        return False
    _audit(session, user_id, "handoff_claim", handoff_id, {})
    return True


def resolve_handoff(session: Session, handoff_id: int, user_id: int, return_to_bot: bool) -> bool:
    """Resolve an open handoff. Returns False if it was not open.

    return_to_bot gives the conversation back to the bot for messages after now only, so the
    backlog never gets a reply (HND-02). Otherwise automation stays paused for this contact.
    """
    conversation_id = session.scalar(
        select(Handoff.conversation_id).where(Handoff.id == handoff_id)
    )
    if conversation_id is None:
        return False
    conversation_lock(session, conversation_id, wait=True)
    resolution = "returned_to_bot" if return_to_bot else "resolved_paused"
    resolved = session.scalar(
        update(Handoff)
        .where(Handoff.id == handoff_id, Handoff.status == "open")
        .values(
            status="resolved", resolved_at=func.now(), resolved_by=user_id, resolution=resolution
        )
        .returning(Handoff.id)
    )
    if resolved is None:
        return False
    if return_to_bot:
        # Staff have handled the backlog, including attachments sent while they owned it.
        session.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(ownership="bot", bot_resume_after=func.now(), pending_attachment=False)
            .execution_options(synchronize_session=False)
        )
    set_label(session, conversation_id, HUMAN_NEEDED, False)
    _browser_mark(session, session.get(Conversation, conversation_id), "label_remove")
    _audit(session, user_id, "handoff_resolve", handoff_id, {"resolution": resolution})
    return True


def return_paused(session: Session, conversation_id: int, user_id: int) -> bool:
    """Give the bot a staff-owned conversation that has no open handoff, as after "Resolve,
    keep bot paused" (HND-02). Like Return to bot: only messages after now get replies.
    Returns False if the bot already owns it or a handoff is open (use its actions)."""
    conversation_lock(session, conversation_id, wait=True)
    if session.scalar(
        select(Handoff.id).where(
            Handoff.conversation_id == conversation_id, Handoff.status == "open"
        )
    ):
        return False
    returned = session.scalar(
        update(Conversation)
        .where(Conversation.id == conversation_id, Conversation.ownership == "human")
        .values(ownership="bot", bot_resume_after=func.now(), pending_attachment=False)
        .returning(Conversation.id)
        .execution_options(synchronize_session=False)
    )
    if returned is None:
        return False
    session.add(AuditLog(actor_id=user_id, action="conversation_return", target_type="conversation",
                         target_id=str(conversation_id), details={}))  # fmt: skip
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


def _browser_mark(session: Session, conv: Conversation, kind: str) -> None:
    """On a browser Page, the bridge marks the chat unread and adds the Human Needed label,
    or takes the label off (design §33, plan §6). Nobody waits for it."""
    if not is_fbweb_page(conv.page_id):
        return
    from app.fbweb import commands  # it opens blockers, which hand off: imported late

    commands.add(
        session, conv.page_id, kind, {"psid": conv.psid}, conv.id, deadline=commands.MARK_DEADLINE
    )
