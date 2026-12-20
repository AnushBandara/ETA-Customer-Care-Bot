"""Sending through the browser bridge (design §33, plan §5.1, §5.3).

One send adds a command and waits for the bridge's result. A command the bridge never took
by its deadline is cancelled, so nothing was typed and it may be retried; one it took but
never answered may have gone out, so it is uncertain and is never sent again.
"""

import time
from typing import Any

from sqlalchemy import func, select, update

from app.db.models.pages import FbwebCommand
from app.db.session import transaction
from app.fbweb import commands
from app.meta import errors
from app.meta.errors import Outcome

POLL = 0.5  # seconds between looks at the result
RESULT_KINDS = {
    "permanent": errors.PERMANENT,
    "auth": errors.AUTH,
    "permission": errors.PERMISSION,
    "uncertain": errors.UNCERTAIN,
}


def numbered(quick_replies: list[dict] | None) -> str:
    """Buttons as a numbered list (plan §5.3): the customer types the number or the words."""
    return "\n".join(f"{n}. {r['title']}" for n, r in enumerate(quick_replies or [], 1))


def with_list(text: str, quick_replies: list[dict] | None) -> str:
    listed = numbered(quick_replies)
    if not listed:
        return text
    return f"{text}\n\n{listed}" if text else listed


def send_text(
    page_id: str, conversation_id: int | None, psid: str, text: str,
    quick_replies: list[dict] | None,
) -> tuple[Outcome, str | None]:  # fmt: skip
    payload = {"psid": psid, "text": with_list(text, quick_replies)}
    return send(page_id, conversation_id, "send_text", payload)


def send_file(
    page_id: str, conversation_id: int | None, psid: str, media_id: int, kind: str,
    quick_replies: list[dict] | None,
) -> tuple[Outcome, str | None]:  # fmt: skip
    """A file; buttons on it follow as one more text bubble, in the same command."""
    payload: dict[str, Any] = {"psid": psid, "media_id": media_id, "kind": kind}
    if listed := numbered(quick_replies):
        payload["after_text"] = listed
    return send(page_id, conversation_id, "send_file", payload)


def send(
    page_id: str, conversation_id: int | None, kind: str, payload: dict[str, Any]
) -> tuple[Outcome, str | None]:
    """Queue the command, then wait for the bridge (plan §5.1)."""
    with transaction() as session:
        if not commands.wanted(session, page_id, payload["psid"]):
            # Off, or test mode and not the test chat: nothing is typed (WEB-03).
            return Outcome(errors.PERMANENT, "fbweb_not_allowed"), None
        command_id = commands.add(session, page_id, kind, payload, conversation_id)
    # ponytail: blocks a worker up to 40 s per bubble; a callback queue if the browser
    # Pages ever carry enough traffic for that to matter.
    while True:
        time.sleep(POLL)
        answer = _check(command_id)
        if answer is not None:
            return answer


def _check(command_id: int) -> tuple[Outcome, str | None] | None:
    with transaction() as session:
        row = session.execute(
            select(
                FbwebCommand.status, FbwebCommand.result,
                FbwebCommand.deadline <= func.now(),
                FbwebCommand.claimed_at + commands.RUN_LIMIT <= func.now(),
            ).where(FbwebCommand.id == command_id)
        ).one()  # fmt: skip
        status, result, late, very_late = row
        result = result or {}
        if status == "done":
            mid = result.get("mid")
            if not mid:  # it says sent but gave no id: it may or may not be there
                return Outcome(errors.UNCERTAIN, "no_message_id"), None
            return Outcome(errors.OK, "ok"), mid
        if status == "failed":
            kind = RESULT_KINDS.get(result.get("outcome"), errors.PERMANENT)
            return Outcome(kind, f"fbweb_{result.get('outcome') or 'failed'}"), None
        if status == "cancelled":
            return _cancelled(result.get("reason"))
        if status == "waiting" and late:
            taken_back = session.execute(
                update(FbwebCommand)
                .where(FbwebCommand.id == command_id, FbwebCommand.status == "waiting")
                .values(
                    status="cancelled",
                    result={"outcome": "cancelled", "reason": commands.LATE},
                    finished_at=func.now(),
                )  # fmt: skip
            ).rowcount
            if taken_back:
                return _cancelled(commands.LATE)
            return None  # the bridge took it just now: wait for its result
        if status == "running" and very_late:
            return Outcome(errors.UNCERTAIN, "fbweb_no_result"), None
        return None


def _cancelled(reason: str | None) -> tuple[Outcome, None]:
    if reason == commands.LATE:
        return Outcome(errors.RETRYABLE, "fbweb_late"), None  # never typed: may retry
    return Outcome(errors.PERMANENT, "fbweb_reset"), None  # back to test: staff answer
