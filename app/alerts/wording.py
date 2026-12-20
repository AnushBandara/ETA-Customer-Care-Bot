"""Plain words for the alerts (design §17.5): what staff read in Telegram and on the dashboard.

Each alert has a short title, what it means, and what to do about it. The texts hold only
counts, ages, and times, never customer data: they go to Telegram.
"""

from datetime import datetime, timedelta
from typing import NamedTuple

from app.display import age, local


class Wording(NamedTuple):
    title: str
    meaning: str
    action: str


DOCKER_UP = (
    "Open Docker Desktop and run: docker compose up -d. If it keeps happening, tell the developer."
)
WORDING: dict[str, Wording] = {
    "webhook_silent": Wording(
        "Facebook messages stopped arriving",
        "Customers may be writing, but the bot is not hearing them. "
        "Or it may only be a quiet time.",
        "Send a test message to the Page. If the bot does not react, check that Docker Desktop "
        "is open and the tunnel (cloudflared) is running.",
    ),
    "worker_down": Wording(
        "A background worker stopped",
        "The part that sends replies has stopped, so customer messages are not being answered.",
        DOCKER_UP,
    ),
    "beat_down": Wording(
        "The scheduler stopped",
        "Checks, alerts, and backups are not running.",
        DOCKER_UP,
    ),
    "fbweb_down": Wording(
        "The Facebook browser stopped",
        "The bot cannot read or answer that Facebook Page. Customers still reach the Page; staff "
        "answer them in Business Suite as usual.",
        "On the computer with the browser, check that the bridge program and its Chrome window "
        "are open and logged in. Restart the bridge if needed (runbook, Facebook by browser).",
    ),
    "queue_stuck": Wording(
        "Replies are stuck in the queue",
        "Customer messages are waiting too long for a reply.",
        "Check that Docker is running, including redis (docker compose up -d). Then look at the "
        "health strip on the Overview page.",
    ),
    "blocker_active": Wording(
        "Automatic replies are switched off",
        "The bot sends no replies until this is fixed. Customers wait for a person.",
        "Open the dashboard and the Spend page. It says why, and how to switch replies back on.",
    ),
    "send_failures": Wording(
        "Replies are failing to send",
        "Facebook is refusing the bot's replies, or not confirming them.",
        "Check the Page and the app in Meta. Tell the developer if it continues.",
    ),
    "label_permission": Wording(
        "Page labels cannot be set",
        "The bot still works, but it cannot put labels on customers in Business Suite.",
        "An admin checks the Page permissions in Meta, then presses Sync labels on the "
        "Settings page.",
    ),
    "budget_near_cap": Wording(
        "The AI budget is almost used up",
        "When the budget is used up, all automatic replies stop.",
        "An admin decides whether to raise the budget on the Spend page.",
    ),
    "backup_failed": Wording(
        "The backup is out of date",
        "If the computer breaks, recent data could be lost.",
        "Check that there is free disk space and that the backup folder can be reached. "
        "Tell the developer.",
    ),
    "review_backlog": Wording(
        "Replies are waiting for review",
        "Nobody has checked these replies yet.",
        "Open the Reviews page and mark the waiting replies.",
    ),
    "database_down": Wording(
        "The bot cannot reach its database",
        "Nothing works without the database: no replies, and the dashboard is limited.",
        "Check that the computer is on and Docker Desktop is running.",
    ),
}

SEVERITY = {"high": ("🔴", "URGENT"), "medium": ("🟠", "WARNING"), "low": ("🔵", "NOTICE")}

# Why automatic replies are stopped, in words (the blocker kinds of design §15.6).
BLOCKER_WORDS = {
    "NO_CAP": "no monthly budget is set",
    "MANUAL_PAUSE": "an admin paused it",
    "BUDGET": "the AI budget is used up",
    "LEDGER_DRIFT": "the AI usage totals do not agree",
    "META_AUTH": "Facebook refused the Page token",
    "META_PERMISSION": "a Facebook permission is missing",
    "TG_AUTH": "Telegram refused the customer bot's token",
    "TG_DISCONNECTED": "the Telegram account disconnected the bot",
    "WEB_LOGIN": "the Facebook browser needs a new login",
    "WEB_BROKEN": "the Facebook browser cannot find its way on the screen",
    "RESTORED": "the database was just restored",
}


def span(delta: timedelta) -> str:
    """A whole number of minutes the way a person says it: 30 min, 1 h, 1 h 30 min, 1 d."""
    minutes = int(delta.total_seconds() // 60)
    if minutes % 1440 == 0:
        return f"{minutes // 1440} d"
    if minutes % 60 == 0:
        return f"{minutes // 60} h"
    return f"{minutes // 60} h {minutes % 60} min" if minutes > 60 else f"{minutes} min"


def title_of(key: str) -> str:
    """The alert's title; an unknown key is shown as readable words."""
    return WORDING[key].title if key in WORDING else key.replace("_", " ").capitalize()


def firing_text(
    key: str,
    severity: str,
    summary: str,
    since: datetime,
    now: datetime,
    repeat: timedelta,
    reminder: bool = False,
) -> str:
    """The message for a problem that has started, or (a reminder) still goes on."""
    icon, label = SEVERITY.get(severity, ("⚪", severity.upper()))
    lines = [f"{icon} {label}{' (reminder)' if reminder else ''} · {title_of(key)}", summary]
    if key in WORDING:
        word = WORDING[key]
        lines += ["", f"What it means: {word.meaning}", f"What to do: {word.action}"]
    lines.append("")
    if reminder:
        lines.append(
            f"Still not fixed. It started {local(since)} ({age(now - since)} ago). "
            f"Next reminder in {span(repeat)}."
        )
    else:
        lines.append(
            f"Started {local(since)}. I will remind you every {span(repeat)} until it is fixed."
        )
    return "\n".join(lines)


def resolved_text(key: str, since: datetime, now: datetime) -> str:
    return (
        f"✅ Fixed · {title_of(key)}\n"
        f"It started {local(since)} and cleared {local(now)} (it lasted {age(now - since)})."
    )
