"""Made-up demo data for clicking through the dashboard (plan S14). Development only.

Usage:
  python -m app.tools.demo seed --user admin@example.com
  python -m app.tools.demo clear

Everything lives on the page id `demo-page` with message keys starting `DEMO_`, uses invented
names, and never touches real customer data. `clear` removes it again.
"""

import argparse
import sys
import uuid
from datetime import timedelta

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.budget.periods import current_period
from app.config import get_settings
from app.db.models.budget import AutomationBlocker, BudgetPeriod, CapChange, ModelAttempt
from app.db.models.conversations import Conversation, Event
from app.db.models.decisions import Decision, OutboundMessage, ReviewItem
from app.db.models.handoffs import ContactLabel, Handoff, Milestone
from app.db.models.jobs import Job
from app.db.models.messages import (
    AllowedLinkDomain,
    ButtonPayload,
    Message,
    MessageTrigger,
    MessageVersion,
)
from app.db.models.pages import Page, PageLabel
from app.db.models.system import AuditLog
from app.db.models.users import User
from app.db.session import transaction
from app.messages import versions

PAGE = "demo-page"  # a Page of its own, so `clear` can remove everything (design §26)
DOMAIN = "example.com"
MODEL = "demo/model"
BOUND = 2175  # a typical reservation, micro-USD
DEMO_CAP = 10_000_000  # $10

MESSAGES = {
    "DEMO_WELCOME": {
        "name": "Demo welcome",
        "description": "Greets a customer who says hello and offers the app link.",
        "model_available": True,
        "variants": {
            "si-Latn": {"text": "Hari {first_name}, app eka ona da?",
                        "text_no_name": "Hari, app eka ona da?"},
            "en": {"text": "Hi {first_name}, would you like the app?",
                   "text_no_name": "Hi, would you like the app?"},
        },
        "buttons": [{"button_id": "DEMO_YES", "target_key": "DEMO_LINK",
                     "labels": {"si-Latn": "Ow", "en": "Yes"}}],
        "triggers": [{"phrase": "hello demo"}],
    },
    "DEMO_LINK": {
        "name": "Demo link",
        "description": "Sends the app download link when the customer asks for the app.",
        "model_available": True,
        "link_message": True,
        "variants": {
            "si": {"text": "මෙන්න https://example.com/app"},
            "si-Latn": {"text": "Menna https://example.com/app"},
            "en": {"text": "Here it is: https://example.com/app"},
        },
        "triggers": [{"phrase": "demo link please"}],
    },
}  # fmt: skip

# Invented customers: name, language, ad id, what happened.
CUSTOMERS = [
    ("Kamal", "si-Latn", "120000000000001", "sent"),
    ("නිමල්", "si", None, "handoff"),
    (None, "en", "120000000000002", "sent"),
    ("Ruwan", "si-Latn", None, "claimed"),
    ("Dilini", "en", "120000000000001", "resolved"),
]
# outcome, state, cost, cost source
ATTEMPTS = [
    ("selected", "settled", 420, "confirmed"),
    ("handoff", "settled", 310, "estimated"),
    ("timeout", "uncertain", None, None),
]


class DemoError(RuntimeError):
    pass


def seed(session: Session, user_id: int) -> dict[str, int]:
    """Add the demo messages, conversations, replies, reviews, handoffs, and model calls."""
    if session.get(Page, PAGE) is not None:
        raise DemoError("Demo data already exists. Run `clear` first.")
    session.add(Page(id=PAGE, name="Demo Page", status="active", created_by=user_id))
    session.flush()
    current_period(session, PAGE).cap_micro = DEMO_CAP  # so its screens show it running
    session.merge(AllowedLinkDomain(domain=DOMAIN))
    # All keys first: a button may point at a message that comes later.
    ids = {
        key: versions.create_message(session, PAGE, key, spec["name"], user_id).id
        for key, spec in MESSAGES.items()
    }
    for key, spec in MESSAGES.items():
        versions.save_version(session, ids[key], spec, user_id)
        versions.enable(session, ids[key], user_id)
    now = session.scalar(select(func.now()))
    for n, (name, language, ad, story) in enumerate(CUSTOMERS, 1):
        at = now - timedelta(hours=6 * n)
        conv = Conversation(
            page_id=PAGE, psid=f"demo-{n}", first_name=name, language=language,
            language_reason="detected", last_inbound_at=at, revision=1,
            first_referral={"ad_id": ad} if ad else None,
            ownership="bot" if story in ("sent", "resolved") else "human",
        )  # fmt: skip
        session.add(conv)
        session.flush()
        event = _event(session, conv, "text", "in", at, "hello demo", revision=1)
        if story == "sent":
            _sent(session, conv, event, ids["DEMO_WELCOME"], at, user_id, reviewed=n == 3)
        else:
            _handed_off(session, conv, event, at, user_id, story)
        if story == "handoff":
            _event(session, conv, "attachment", "in", at + timedelta(minutes=1), None,
                   attachment_types=["image"])  # fmt: skip
    _attempts(session)
    return {"messages": len(MESSAGES), "conversations": len(CUSTOMERS)}


def _event(session, conv, kind, direction, at, text, revision=None, **fields) -> Event:
    event = Event(
        page_id=PAGE, source_key=f"demo-{conv.psid}-{kind}-{at.timestamp()}",
        conversation_id=conv.id, kind=kind, direction=direction, meta_ts=at, text=text,
        actionable=direction == "in", revision=revision, **fields,
    )  # fmt: skip
    session.add(event)
    session.flush()
    return event


def _sent(session, conv, event, message_id, at, user_id, reviewed: bool) -> None:
    version = session.get(MessageVersion, session.get(Message, message_id).current_version_id)
    decision = Decision(
        conversation_id=conv.id, trigger_event_id=event.id, revision=1, path="rule",
        status="sent", language=conv.language, language_reason="detected", message_id=message_id,
    )  # fmt: skip
    session.add(decision)
    session.flush()
    variant = version.variants[conv.language]
    name = conv.first_name
    text = variant["text"].replace("{first_name}", name) if name else variant["text_no_name"]
    out = OutboundMessage(
        decision_id=decision.id, conversation_id=conv.id, message_id=message_id,
        message_version_id=version.id, language=conv.language, used_name=bool(name),
        rendered_text=text, status="sent", meta_mid=f"demo-mid-{conv.psid}",
        dispatched_at=at + timedelta(seconds=3), accepted_at=at + timedelta(seconds=4),
    )  # fmt: skip
    session.add(out)
    session.flush()
    review = ReviewItem(outbound_id=out.id)
    if reviewed:
        review.status, review.verdict, review.reviewer_id = "done", "correct", user_id
        review.reviewed_at = at + timedelta(hours=1)
    session.add(review)
    conv.last_bot_message_id, conv.last_bot_sent_at = message_id, out.accepted_at
    session.add(Milestone(conversation_id=conv.id, kind="LINK_SENT", evidence=f"outbound:{out.id}"))


def _handed_off(session, conv, event, at, user_id, story: str) -> None:
    session.add(
        Decision(
            conversation_id=conv.id, trigger_event_id=event.id, revision=1, path="handoff",
            status="handed_off", language=conv.language, language_reason="detected",
            handoff_reason="SENSITIVE_TOPIC",
        )
    )  # fmt: skip
    handoff = Handoff(
        conversation_id=conv.id, status="open", primary_reason="SENSITIVE_TOPIC",
        reasons=["SENSITIVE_TOPIC"], opened_at=at,
    )  # fmt: skip
    if story in ("claimed", "resolved"):
        handoff.assignee_id, handoff.claimed_at = user_id, at + timedelta(minutes=12)
    if story == "resolved":
        handoff.status, handoff.resolution = "resolved", "returned_to_bot"
        handoff.resolved_at, handoff.resolved_by = at + timedelta(hours=1), user_id
    session.add(handoff)
    _event(session, conv, "echo_staff", "out", at + timedelta(minutes=15),
           "Staff will help you here.")  # fmt: skip


def _attempts(session) -> None:
    """Demo model calls, with the ledger totals they would leave behind."""
    period = current_period(session, PAGE, lock=True)
    for outcome, state, cost, source in ATTEMPTS:
        session.add(
            ModelAttempt(
                request_id=uuid.uuid4(), period_id=period.id, purpose="live", model=MODEL,
                price_version="demo", reserved_micro=BOUND, cost_micro=cost, cost_source=source,
                state=state, outcome=outcome, dispatched_at=func.now(),
                settled_at=func.now() if state == "settled" else None,
            )
        )  # fmt: skip
        if state == "settled":
            period.settled_micro += cost
        else:
            period.reserved_micro += BOUND


def clear(session: Session) -> int:
    """Remove every demo row and undo the demo ledger totals. Returns conversations removed."""
    convs = select(Conversation.id).where(Conversation.page_id == PAGE).scalar_subquery()
    outbound = select(OutboundMessage.id).where(OutboundMessage.conversation_id.in_(convs))
    session.execute(delete(ReviewItem).where(ReviewItem.outbound_id.in_(outbound)))
    for model in (Milestone, ContactLabel, Job, Handoff, OutboundMessage, Decision, Event):
        session.execute(delete(model).where(model.conversation_id.in_(convs)))
    removed = session.execute(delete(Conversation).where(Conversation.page_id == PAGE)).rowcount
    periods = select(BudgetPeriod.id).where(BudgetPeriod.page_id == PAGE)
    # Demo calls seeded before Pages existed sit in a live Page's period: undo their totals.
    for attempt in session.scalars(
        select(ModelAttempt).where(
            ModelAttempt.model == MODEL, ~ModelAttempt.period_id.in_(periods)
        )
    ):
        period = session.get(BudgetPeriod, attempt.period_id, with_for_update=True)
        if attempt.state == "settled":
            period.settled_micro = max(0, period.settled_micro - (attempt.cost_micro or 0))
        else:
            period.reserved_micro = max(0, period.reserved_micro - attempt.reserved_micro)
    session.execute(
        delete(ModelAttempt).where(
            or_(ModelAttempt.period_id.in_(periods), ModelAttempt.model == MODEL)
        )
    )
    session.execute(delete(CapChange).where(CapChange.period_id.in_(periods)))
    session.execute(delete(BudgetPeriod).where(BudgetPeriod.page_id == PAGE))
    session.execute(delete(AutomationBlocker).where(AutomationBlocker.page_id == PAGE))
    session.execute(delete(PageLabel).where(PageLabel.page_id == PAGE))
    # The demo Page's messages, and DEMO_* messages seeded before Pages existed.
    demo = session.scalars(
        select(Message.id).where(or_(Message.page_id == PAGE, Message.key.like("DEMO\\_%")))
    ).all()
    session.execute(
        delete(AuditLog).where(
            AuditLog.target_type == "message", AuditLog.target_id.in_([str(i) for i in demo])
        )
    )
    session.execute(delete(MessageTrigger).where(MessageTrigger.message_id.in_(demo)))
    session.execute(delete(ButtonPayload).where(ButtonPayload.message_id.in_(demo)))
    session.execute(update(Message).where(Message.id.in_(demo)).values(current_version_id=None))
    session.execute(delete(MessageVersion).where(MessageVersion.message_id.in_(demo)))
    session.execute(delete(Message).where(Message.id.in_(demo)))
    session.execute(delete(Page).where(Page.id == PAGE))
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tools.demo")
    commands = parser.add_subparsers(dest="command", required=True)
    seed_cmd = commands.add_parser("seed", help="add demo data")
    seed_cmd.add_argument("--user", required=True, help="email of the admin who authors it")
    commands.add_parser("clear", help="remove demo data")
    args = parser.parse_args(argv)
    if get_settings().app_env != "dev":
        print("Demo data is for development only (APP_ENV=dev).", file=sys.stderr)
        return 1
    try:
        with transaction() as session:
            if args.command == "clear":
                print(f"Removed {clear(session)} demo conversations.")
                return 0
            user = session.scalar(select(User.id).where(User.email == args.user.strip().lower()))
            if user is None:
                raise DemoError(f"No user {args.user}. Create one with app.tools.users first.")
            counts = seed(session, user)
    except (DemoError, versions.InvalidMessage) as exc:
        print(f"Not seeded: {exc}", file=sys.stderr)
        return 1
    print(f"Seeded {counts['messages']} messages and {counts['conversations']} conversations.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
