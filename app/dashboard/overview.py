"""Overview: the design §16.4 metrics with filters, a health strip, and the alert banner
(requirements §7). Every number is SQL over the live tables; no metrics service."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import text

from app.alerts.health import STALE
from app.budget.blockers import active_blockers
from app.config import get_settings
from app.dashboard import charts
from app.dashboard.auth import Rep
from app.dashboard.common import now, page, scope_ids
from app.db.session import transaction
from app.pages import language_codes

DEFAULT_DAYS = 7
OUTCOMES = {"": "Any", "automated": "Got an automated reply", "handed_off": "Handed to staff"}

# Conversations that match the filters. Every metric below is limited to them.
CONVS = """
WITH convs AS (
  SELECT c.id FROM conversations c
  WHERE (CAST(:pages AS text[]) IS NULL OR c.page_id = ANY(CAST(:pages AS text[])))
    AND (:language = '' OR c.language = :language)
    AND (:source = ''
         OR (:source = 'unknown' AND c.first_referral->>'ad_id' IS NULL)
         OR c.first_referral->>'ad_id' = :source)
    AND (:outcome = ''
         OR (:outcome = 'automated' AND EXISTS (
               SELECT 1 FROM outbound_messages o WHERE o.conversation_id = c.id
               AND o.status = 'sent' AND o.accepted_at >= :start AND o.accepted_at < :end))
         OR (:outcome = 'handed_off' AND EXISTS (
               SELECT 1 FROM handoffs h WHERE h.conversation_id = c.id
               AND h.opened_at >= :start AND h.opened_at < :end)))
)
"""

METRICS = {
    "new_conversations": """
        SELECT count(*) FROM conversations c JOIN convs USING (id)
        WHERE c.created_at >= :start AND c.created_at < :end""",
    "inbound": """
        SELECT count(*) FROM events e JOIN convs ON convs.id = e.conversation_id
        WHERE e.direction = 'in' AND e.actionable AND e.meta_ts >= :start AND e.meta_ts < :end""",
    "inbound_conversations": """
        SELECT count(DISTINCT e.conversation_id) FROM events e
        JOIN convs ON convs.id = e.conversation_id
        WHERE e.direction = 'in' AND e.actionable AND e.meta_ts >= :start AND e.meta_ts < :end""",
    "sent": """
        SELECT count(*) FROM outbound_messages o JOIN convs ON convs.id = o.conversation_id
        WHERE o.status = 'sent' AND o.accepted_at >= :start AND o.accepted_at < :end""",
    "first_response": """
        SELECT count(*) FROM conversations c JOIN convs USING (id)
        WHERE c.created_at >= :start AND c.created_at < :end
          AND (SELECT d.status FROM decisions d WHERE d.conversation_id = c.id
               ORDER BY d.created_at, d.id LIMIT 1) = 'sent'""",
    "handoffs_opened": """
        SELECT count(*) FROM handoffs h JOIN convs ON convs.id = h.conversation_id
        WHERE h.opened_at >= :start AND h.opened_at < :end""",
    "open_handoffs": """
        SELECT count(*) FROM handoffs h JOIN convs ON convs.id = h.conversation_id
        WHERE h.status = 'open'""",
}

GROUPS = {
    "handoff_reasons": """
        SELECT h.primary_reason, count(*) FROM handoffs h JOIN convs ON convs.id = h.conversation_id
        WHERE h.opened_at >= :start AND h.opened_at < :end GROUP BY 1 ORDER BY 2 DESC, 1""",
    "languages": """
        SELECT coalesce(d.language, 'unknown'), count(*) FROM decisions d
        JOIN convs ON convs.id = d.conversation_id
        WHERE d.created_at >= :start AND d.created_at < :end GROUP BY 1 ORDER BY 2 DESC, 1""",
    "referrals": """
        SELECT coalesce(c.first_referral->>'ad_id', 'unknown'), count(*) FROM conversations c
        JOIN convs USING (id) WHERE c.created_at >= :start AND c.created_at < :end
        GROUP BY 1 ORDER BY 2 DESC, 1""",
    "funnel": """
        SELECT m.kind, count(DISTINCT m.conversation_id) FROM milestones m
        JOIN convs ON convs.id = m.conversation_id
        WHERE m.recorded_at >= :start AND m.recorded_at < :end GROUP BY 1 ORDER BY 1""",
    "verdicts": """
        SELECT r.verdict, count(*) FROM review_items r
        JOIN outbound_messages o ON o.id = r.outbound_id JOIN convs ON convs.id = o.conversation_id
        WHERE r.status = 'done' AND r.reviewed_at >= :start AND r.reviewed_at < :end
        GROUP BY 1 ORDER BY 2 DESC, 1""",
}

WAITS = """
SELECT
  percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM h.claimed_at - h.opened_at)),
  percentile_cont(0.9) WITHIN GROUP (ORDER BY extract(epoch FROM h.claimed_at - h.opened_at)),
  percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM h.resolved_at - h.opened_at)),
  percentile_cont(0.9) WITHIN GROUP (ORDER BY extract(epoch FROM h.resolved_at - h.opened_at))
FROM handoffs h JOIN convs ON convs.id = h.conversation_id
WHERE h.opened_at >= :start AND h.opened_at < :end
"""

# The same counts per local day, for the chart.
DAILY = {
    "Customer messages": """
        SELECT date(timezone(:tz, e.meta_ts)), count(*) FROM events e
        JOIN convs ON convs.id = e.conversation_id
        WHERE e.direction = 'in' AND e.actionable AND e.meta_ts >= :start AND e.meta_ts < :end
        GROUP BY 1""",
    "Auto-replies": """
        SELECT date(timezone(:tz, o.accepted_at)), count(*) FROM outbound_messages o
        JOIN convs ON convs.id = o.conversation_id
        WHERE o.status = 'sent' AND o.accepted_at >= :start AND o.accepted_at < :end
        GROUP BY 1""",
    "Handoffs": """
        SELECT date(timezone(:tz, h.opened_at)), count(*) FROM handoffs h
        JOIN convs ON convs.id = h.conversation_id
        WHERE h.opened_at >= :start AND h.opened_at < :end GROUP BY 1""",
}

router = APIRouter()


def daily(session, params: dict, first: date, last: date) -> dict:
    series = [
        (name, dict(session.execute(text(CONVS + sql), params).all()))
        for name, sql in DAILY.items()
    ]
    return charts.per_day(charts.days_between(first, last), series)


def period(start: str, end: str, today: date) -> tuple[date, date]:
    """The chosen days, inclusive, in the display time zone. Bad input means the default."""
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        first, last = today - timedelta(days=DEFAULT_DAYS - 1), today
    return (first, last) if first <= last else (last, first)


def metrics(session, params: dict) -> dict:
    values = {name: session.scalar(text(CONVS + sql), params) for name, sql in METRICS.items()}
    groups = {
        name: session.execute(text(CONVS + sql), params).all() for name, sql in GROUPS.items()
    }
    waits = session.execute(text(CONVS + WAITS), params).one()
    reviewed = sum(count for _, count in groups["verdicts"])
    correct = sum(count for verdict, count in groups["verdicts"] if verdict == "correct")
    return {
        **values,
        **groups,
        "automation_rate": values["sent"] / values["inbound"] if values["inbound"] else None,
        "first_response_rate": (
            values["first_response"] / values["new_conversations"]
            if values["new_conversations"] else None
        ),
        "claim_wait": [timedelta(seconds=s) if s is not None else None for s in waits[:2]],
        "resolve_wait": [timedelta(seconds=s) if s is not None else None for s in waits[2:]],
        "reviewed": reviewed,
        "review_quality": correct / reviewed if reviewed else None,
    }  # fmt: skip


HEALTH = {
    "heartbeats": "SELECT component, instance, at FROM heartbeats ORDER BY component, instance",
    "oldest": """SELECT min(due_at) FROM jobs
                 WHERE status = 'pending' AND kind IN ('decide', 'send') AND due_at <= now()""",
    "last_webhook": "SELECT max(received_at) FROM events",
    "queues": "SELECT queue, count(*) FROM jobs WHERE status = 'pending' GROUP BY 1 ORDER BY 1",
    "bad_sends": """SELECT count(*) FROM outbound_messages o
                    JOIN decisions d ON d.id = o.decision_id
                    WHERE o.status IN ('failed', 'uncertain')
                      AND d.created_at > now() - interval '1 day'""",
    "label_backlog": "SELECT count(*) FROM contact_labels WHERE sync_status <> 'synced'",
    # S16 records a 'backup' heartbeat after each successful backup.
    "last_backup": "SELECT max(at) FROM heartbeats WHERE component = 'backup'",
    "alerts": """SELECT key, summary, first_at FROM alerts
                 WHERE status = 'firing' ORDER BY first_at""",
}


def health(session) -> dict:
    current = now(session)
    oldest = session.scalar(text(HEALTH["oldest"]))
    heartbeats = session.execute(text(HEALTH["heartbeats"])).all()
    return {
        "last_webhook": session.scalar(text(HEALTH["last_webhook"])),
        "heartbeats": [
            (c, i, at, current - at > STALE) for c, i, at in heartbeats if c != "backup"
        ],
        "queues": session.execute(text(HEALTH["queues"])).all(),
        "oldest_job": current - oldest if oldest else None,
        "bad_sends": session.scalar(text(HEALTH["bad_sends"])),
        "label_backlog": session.scalar(text(HEALTH["label_backlog"])),
        "last_backup": session.scalar(text(HEALTH["last_backup"])),
        "alerts": session.execute(text(HEALTH["alerts"])).all(),
    }


@router.get("/", response_class=HTMLResponse)
def overview_page(request: Request, staff: Rep, start: str = "", end: str = "",
                  language: str = "", source: str = "", outcome: str = ""):  # fmt: skip
    tz = ZoneInfo(get_settings().tz_display)
    first, last = period(start, end, datetime.now(tz).date())
    with transaction() as session:
        languages = language_codes(session)
        filters = {
            "language": language if language in languages else "",
            "source": source.strip()[:64],
            "outcome": outcome if outcome in OUTCOMES else "",
        }
        params = {
            **filters,
            "pages": scope_ids(session, request),  # the header's Page choice (§26.7)
            "start": datetime.combine(first, time(), tz),
            "end": datetime.combine(last + timedelta(days=1), time(), tz),
        }
        view = metrics(session, params)
        chart = daily(session, {**params, "tz": tz.key}, first, last)
        status = health(session)
        blockers = active_blockers(session)
        sources = session.scalars(
            text(
                "SELECT DISTINCT first_referral->>'ad_id' FROM conversations "
                "WHERE first_referral->>'ad_id' IS NOT NULL ORDER BY 1 LIMIT 200"
            )
        ).all()
    return page(request, "overview.html", staff, m=view, chart=chart, h=status, blockers=blockers,
                first=first, last=last, filters=filters, languages=languages,
                outcomes=OUTCOMES, sources=sources)  # fmt: skip
