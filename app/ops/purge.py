"""Forgetting customer data, and the daily purge (design §18 data deletion, §8.6).

`forget` nulls customer text and names but keeps rows, counts, and ids, so metrics and
history stay whole: `events.text` (and a referral event's `ref`), `outbound_messages.
rendered_text`, `conversations.first_name`, and referral details beyond the ad id and time.
Staff use it on one conversation (Delete customer data). The purge applies it to everything
older than `retention_days_text` once the owner sets that; until then it keeps all text.
"""

import logging
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.db.models.users import Session as StaffSession
from app.db.models.users import login_attempts
from app.db.session import transaction
from app.db.settings import get_setting
from app.jobs.celery_app import app

log = logging.getLogger(__name__)

ATTEMPTS_KEPT = timedelta(days=1)  # far longer than the 15-minute rate-limit window

# Referral details shrink to the ad id and time, which the Overview counts by.
_REFERRAL = (
    "CASE WHEN jsonb_typeof({c}) = 'object' THEN "
    "jsonb_strip_nulls(jsonb_build_object('ad_id', {c}->'ad_id', 'at', {c}->'at')) "
    "ELSE {c} END"
)
_EVENTS = """
UPDATE events SET text = NULL, payload = CASE WHEN kind = 'referral' THEN NULL ELSE payload END
WHERE ({where}) AND (text IS NOT NULL OR (kind = 'referral' AND payload IS NOT NULL))
"""
_OUTBOUND = """
UPDATE outbound_messages SET rendered_text = NULL
WHERE ({where}) AND rendered_text IS NOT NULL
"""
# Built from the constant above only; values are bound parameters.
_CONVERSATIONS = f"""
UPDATE conversations SET first_name = NULL, updated_at = now(),
  first_referral = {_REFERRAL.format(c="first_referral")},
  last_referral = {_REFERRAL.format(c="last_referral")}
WHERE ({{where}}) AND (first_name IS NOT NULL
  OR first_referral IS DISTINCT FROM {_REFERRAL.format(c="first_referral")}
  OR last_referral IS DISTINCT FROM {_REFERRAL.format(c="last_referral")})
"""  # noqa: S608


def forget(
    session: Session, conversation_id: int | None = None, before: datetime | None = None
) -> dict[str, int]:
    """Null the customer data of one conversation, or of everything older than `before`.
    Returns how many rows changed per table."""
    if (conversation_id is None) == (before is None):
        raise ValueError("give exactly one of conversation_id and before")
    if conversation_id is not None:
        wheres = ("conversation_id = :v", "conversation_id = :v", "id = :v")
        value: int | datetime = conversation_id
    else:
        wheres = (
            "received_at < :v",
            "decision_id IN (SELECT id FROM decisions WHERE created_at < :v)",
            "coalesce(last_inbound_at, created_at) < :v",
        )
        value = before
    counts = {}
    for table, sql, where in zip(
        ("events", "outbound_messages", "conversations"),
        (_EVENTS, _OUTBOUND, _CONVERSATIONS),
        wheres,
        strict=True,
    ):
        counts[table] = session.execute(text(sql.format(where=where)), {"v": value}).rowcount
    return counts


def retention_days(session: Session) -> int | None:
    """The owner's text retention in days, or None to keep text. A value below 1 or not a
    number is ignored, so a bad entry can never erase everything at once."""
    value = get_setting(session, "retention_days_text")
    if value is None:
        return None
    try:
        days = int(value)
    except (TypeError, ValueError):
        days = 0
    if days < 1:
        log.warning("retention_days_text ignored: not a whole number of days of at least 1")
        return None
    return days


def purge(session: Session) -> dict[str, int]:
    now = session.scalar(select(func.now()))
    counts = {
        "sessions": session.execute(
            delete(StaffSession).where(StaffSession.expires_at < now)
        ).rowcount,
        "login_attempts": session.execute(
            delete(login_attempts).where(login_attempts.c.at < now - ATTEMPTS_KEPT)
        ).rowcount,
    }
    days = retention_days(session)
    if days is not None:
        counts |= forget(session, before=now - timedelta(days=days))
    return counts


@app.task(ignore_result=True)
def purge_expired() -> None:
    """Beat task, daily at 04:00 Asia/Colombo."""
    with transaction() as session:
        counts = purge(session)
    log.info("purge_expired: %s", counts)
