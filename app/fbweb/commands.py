"""The bridge's work queue, its heartbeat, and each browser Page's mode (design §33; plan
§4.4, §5.1, §6, §7).

A command is added by the bot (a send, the test reply, a handoff mark) and taken by the bridge,
oldest first. The bridge never takes one after its deadline, so a sender that gave up can be
sure nothing was typed. Mode: off (the bridge does nothing), test (only the test chat), live.
A new bridge session, a lost login, or a changed screen goes back to test (WEB-03).
"""

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, func, select, update
from sqlalchemy.orm import Session

from app.budget.blockers import open_blocker
from app.db.models.pages import FbwebCommand, Page
from app.db.models.system import AuditLog
from app.db.session import transaction
from app.fbweb import PAGE_PREFIX
from app.jobs.heartbeats import record_heartbeat

log = logging.getLogger(__name__)

# A send job waits in a worker that is stopped after 45 s, so: taken within 15 s, done 25 s
# after being taken. A late take is retried; a taken send with no result goes to staff.
SEND_DEADLINE = timedelta(seconds=15)
RUN_LIMIT = timedelta(seconds=25)
STALE = timedelta(minutes=2)  # running this long with no result: given up (marks: retried)
TEST_DEADLINE = timedelta(minutes=2)  # nobody waits on the test reply
MARK_DEADLINE = timedelta(minutes=10)
MARK_ATTEMPTS = 3  # a handoff mark is tried this often, then given up quietly (plan §6)
MARKS = ("mark_handoff", "label_remove")
MAX_CHATS = 20  # recent chats kept for choosing the test chat
FRESH = timedelta(minutes=2)  # a bridge report older than this means it stopped
RESET = "bridge_reset"  # a waiting command cancelled because the mode went back to test
LATE = "deadline"  # a waiting command the bridge did not take in time
HEARTBEAT = "fbweb"  # heartbeats.component; the instance is the Page id
BLOCKERS = {"auth": "WEB_LOGIN", "permission": "WEB_BROKEN"}
STATE_BLOCKERS = {"login_needed": "WEB_LOGIN", "broken": "WEB_BROKEN"}
# Random wait ranges in seconds (plan §5.4). An admin changes them per Page.
DEFAULT_DELAYS: dict[str, list[float]] = {
    "click": [0.4, 1.5],
    "open_chat": [1.0, 4.0],
    "read": [2.0, 8.0],
    "typing": [1.5, 6.0],
    "bubble": [1.0, 3.0],
    "inbox": [2.0, 5.0],
    "break_every": [1200.0, 2400.0],
    "break_for": [30.0, 120.0],
}
MAX_DELAY = 3600.0  # the breaks
MAX_ACTION_DELAY = 8.0  # one wait inside a send, so a send fits RUN_LIMIT
LONG_DELAYS = ("inbox", "break_every", "break_for")


class FbwebError(ValueError):
    """A dashboard action that cannot be done now. The message is for the admin."""


def page_id_of(facebook_page_id: str) -> str:
    return PAGE_PREFIX + facebook_page_id


def add(
    session: Session, page_id: str, kind: str, payload: dict[str, Any],
    conversation_id: int | None = None, deadline: timedelta = SEND_DEADLINE,
) -> int:  # fmt: skip
    """Queue a command in the caller's transaction. Returns its id."""
    command = FbwebCommand(
        page_id=page_id, kind=kind, payload=payload, conversation_id=conversation_id,
        deadline=session.scalar(select(func.now())) + deadline,
    )  # fmt: skip
    session.add(command)
    session.flush()
    return command.id


def claim_next(page_id: str) -> dict[str, Any]:
    """The bridge's poll: its mode and the oldest waiting command it may still start."""
    with transaction() as session:
        page = session.get(Page, page_id)
        if not _in_use(page):
            return {"mode": "off", "command": None}
        now = session.scalar(select(func.now()))
        session.execute(  # waiting past the deadline: the sender gives up, so never start it
            update(FbwebCommand)
            .where(
                FbwebCommand.page_id == page_id,
                FbwebCommand.status == "waiting",
                FbwebCommand.deadline <= now,
            )
            .values(
                status="cancelled", result={"outcome": "cancelled", "reason": LATE}, finished_at=now
            )  # fmt: skip
        )
        stale = FbwebCommand.claimed_at <= now - STALE
        retry = and_(FbwebCommand.kind.in_(MARKS), FbwebCommand.attempts < MARK_ATTEMPTS)
        session.execute(  # taken, but the bridge never answered (it crashed or lost the call)
            update(FbwebCommand)
            .where(FbwebCommand.page_id == page_id, FbwebCommand.status == "running", stale)
            .values(
                status=case((retry, "waiting"), else_="failed"),
                finished_at=case((retry, None), else_=now),
                result={"outcome": "failed", "reason": "no result"},
            )
        )
        command = None
        if page.fbweb_mode != "off":
            command = session.scalars(
                select(FbwebCommand)
                .where(FbwebCommand.page_id == page_id, FbwebCommand.status == "waiting")
                .order_by(FbwebCommand.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).first()
        if command is None:
            return {"mode": page.fbweb_mode, "command": None}
        command.status, command.claimed_at = "running", now
        command.attempts += 1
        return {
            "mode": page.fbweb_mode,
            "command": {
                "id": command.id, "kind": command.kind, "payload": command.payload,
                "deadline": command.deadline.isoformat(),
            },
        }  # fmt: skip


def save_result(page_id: str, command_id: int, result: dict[str, Any]) -> bool:
    """Record what the bridge did. False if the command is not one it is running."""
    outcome = str(result.get("outcome", ""))
    kept = {"outcome": outcome, "reason": str(result.get("reason", ""))[:200]}
    if result.get("mid"):
        kept["mid"] = str(result["mid"])[:200]
    with transaction() as session:
        command = session.scalars(
            select(FbwebCommand)
            .where(FbwebCommand.id == command_id, FbwebCommand.page_id == page_id)
            .with_for_update()
        ).one_or_none()
        if command is None or command.status != "running":
            return False
        now = session.scalar(select(func.now()))
        command.result, command.finished_at = kept, now
        if outcome == "ok":
            command.status = "done"
        elif command.kind in MARKS and command.attempts < MARK_ATTEMPTS:
            command.status, command.finished_at = "waiting", None  # try again (plan §6)
        else:
            command.status = "failed"
        page = session.get(Page, page_id, with_for_update=True)
        if (
            command.kind == "send_test"
            and outcome == "ok"
            and command.payload.get("session") == page.fbweb_session
        ):
            page.fbweb_test_ok_at = now
        if outcome in BLOCKERS:
            # Not ready until the bridge reports fine again: a Resume now would be refused.
            state = {v: k for k, v in STATE_BLOCKERS.items()}[BLOCKERS[outcome]]
            page.fbweb_state = {**(page.fbweb_state or {}), "state": state}
            go_back_to_test(session, page)
            open_blocker(session, BLOCKERS[outcome], f"bridge: {kept['reason']}", page_id=page_id)
        if command.status == "failed" and command.kind in MARKS:
            log.warning("fbweb %s %s gave up: %s", command.kind, command.id, kept["reason"])
        return True


def heartbeat(page_id: str, report: dict[str, Any]) -> dict[str, Any] | None:
    """Save the bridge's report and answer with its mode, test chat, and delays. None if the
    Page is not a browser Page in use."""
    state = str(report.get("state", "ok"))
    chats = [
        {"psid": str(c.get("psid", ""))[:64], "name": str(c.get("name", ""))[:100],
         "at": c.get("at")}
        for c in (report.get("chats") or [])[:MAX_CHATS]
        if isinstance(c, dict) and c.get("psid")
    ]  # fmt: skip
    with transaction() as session:
        page = session.get(Page, page_id, with_for_update=True)
        if not _in_use(page):
            return None
        session_id = str(report.get("session", ""))[:100] or None
        if session_id != page.fbweb_session:
            page.fbweb_session, page.fbweb_test_ok_at = session_id, None
            go_back_to_test(session, page)
        if state in STATE_BLOCKERS:
            go_back_to_test(session, page)
            open_blocker(session, STATE_BLOCKERS[state], f"bridge: {state}", page_id=page_id)
        page.fbweb_state = {
            "state": state,
            "logged_in": state != "login_needed",
            "inbox_at": report.get("inbox_at"),
            "error": str(report.get("error") or "")[:200] or None,
            "chats": chats or (page.fbweb_state or {}).get("chats", []),
            "at": session.scalar(select(func.now())).isoformat(),
        }
        answer = {
            "mode": page.fbweb_mode, "test_psid": page.fbweb_test_psid, "delays": delays(page)
        }  # fmt: skip
    record_heartbeat(HEARTBEAT, page_id)
    return answer


def go_back_to_test(session: Session, page: Page) -> None:
    """Live becomes test (off stays off), and waiting sends are dropped: they hand off
    (WEB-03). Handoff marks stay: staff find chats by them (S30.10 review)."""
    if page.fbweb_mode == "live":
        page.fbweb_mode = "test"
    session.execute(
        update(FbwebCommand)
        .where(
            FbwebCommand.page_id == page.id,
            FbwebCommand.status == "waiting",
            FbwebCommand.kind.not_in(MARKS),
        )
        .values(
            status="cancelled",
            result={"outcome": "cancelled", "reason": RESET},
            finished_at=func.now(),
        )  # fmt: skip
    )


def delays(page: Page) -> dict[str, list[float]]:
    return {**DEFAULT_DELAYS, **(page.fbweb_delays or {})}


def wanted(session: Session, page_id: str, psid: str) -> bool:
    """Whether the bot works on this chat now: every chat when live, only the test chat in
    test, none when off."""
    page = session.get(Page, page_id)
    if not _in_use(page):
        return False
    if page.fbweb_mode == "live":
        return True
    return page.fbweb_mode == "test" and psid == page.fbweb_test_psid


def bridge_ready(session: Session, page: Page) -> bool:
    """The bridge reported in, logged in and fine, in the last 2 minutes."""
    state = page.fbweb_state or {}
    if state.get("state") != "ok" or not state.get("at"):
        return False
    return session.scalar(select(func.now())) - datetime.fromisoformat(state["at"]) <= FRESH


def last_test(session: Session, page_id: str) -> FbwebCommand | None:
    return session.scalars(
        select(FbwebCommand)
        .where(FbwebCommand.page_id == page_id, FbwebCommand.kind == "send_test")
        .order_by(FbwebCommand.id.desc())
        .limit(1)
    ).first()


# ---- Dashboard actions (admin; audited) -------------------------------------------------


def add_browser_page(session: Session, facebook_page_id: str, name: str, user_id: int) -> str:
    """A Facebook Page answered through the browser (plan §7.4). Like any new Page it starts
    with a cap of 0 (NO_CAP) and the built-in languages, and the bridge starts off."""
    from app.budget.periods import current_period
    from app.pages import PageError, _audit, _name, forget_connected

    facebook_page_id = facebook_page_id.strip()
    if not facebook_page_id.isdigit() or len(facebook_page_id) > 30:
        raise PageError("The Facebook Page ID is a number (Page settings, About).")
    page_id = page_id_of(facebook_page_id)
    if session.get(Page, facebook_page_id) is not None:
        raise PageError("This Page is already connected with its token. Use that instead.")
    page = session.get(Page, page_id, with_for_update=True)
    if page is not None and page.status != "removed":
        raise PageError(f"{page.name} is already added.")
    if page is None:
        page = Page(id=page_id, name="", channel="fbweb", created_by=user_id)
        session.add(page)
    page.name, page.status = _name(name), "active"
    page.fbweb_mode, page.fbweb_session, page.fbweb_test_ok_at = "off", None, None
    session.flush()
    if current_period(session, page.id, lock=True).cap_micro <= 0:
        open_blocker(session, "NO_CAP", "New Page. Set a monthly cap above 0.", user_id, page.id)
    _audit(session, user_id, "page_add", page.id, {"name": page.name, "channel": "fbweb"})
    forget_connected()
    return page_id


def sends_last_hour(session: Session, page_id: str) -> int:
    return session.scalar(
        select(func.count())
        .select_from(FbwebCommand)
        .where(
            FbwebCommand.page_id == page_id,
            FbwebCommand.kind.in_(("send_text", "send_file")),
            FbwebCommand.status == "done",
            FbwebCommand.finished_at >= func.now() - timedelta(hours=1),
        )
    )


def set_mode(session: Session, page_id: str, mode: str, user_id: int) -> None:
    """Start (live), Stop (test), or Off. Start needs a sent test reply in this login and a
    bridge that reported in, logged in, in the last 2 minutes (WEB-03)."""
    page = _browser_page(session, page_id)
    if mode not in ("off", "test", "live"):
        raise FbwebError("Unknown mode.")
    if mode == "live":
        if page.fbweb_test_ok_at is None:
            raise FbwebError("Send a test reply first, and check that it arrived.")
        if not bridge_ready(session, page):
            raise FbwebError("The browser has not reported in, logged in, in the last 2 minutes.")
    else:
        go_back_to_test(session, page)
    page.fbweb_mode = mode
    _audit(session, user_id, f"fbweb_{mode}", page_id)


def choose_test_chat(session: Session, page_id: str, psid: str, user_id: int) -> None:
    page = _browser_page(session, page_id)
    known = {c["psid"] for c in (page.fbweb_state or {}).get("chats", [])}
    if psid not in known:
        raise FbwebError("Choose one of the chats the browser saw.")
    if psid != page.fbweb_test_psid:
        page.fbweb_test_psid, page.fbweb_test_ok_at = psid, None  # a new chat: a new check
        go_back_to_test(session, page)
    _audit(session, user_id, "fbweb_test_chat", page_id)


def send_test(session: Session, page_id: str, text: str, user_id: int) -> int:
    """Queue the test reply to the test chat. Its result shows on the Page screen. It skips
    the reply gates on purpose: it is not a reply to a customer."""
    page = _browser_page(session, page_id)
    if page.fbweb_mode == "off":
        raise FbwebError("Turn the browser on (Test) first.")
    if not page.fbweb_test_psid:
        raise FbwebError("Choose a test chat first.")
    if not page.fbweb_session:
        raise FbwebError("The browser has not reported in yet.")
    text = text.strip()
    if not text:
        raise FbwebError("Write the test text.")
    payload = {"psid": page.fbweb_test_psid, "text": text[:500], "session": page.fbweb_session}
    command_id = add(session, page_id, "send_test", payload, deadline=TEST_DEADLINE)
    _audit(session, user_id, "fbweb_send_test", page_id)
    return command_id


def save_delays(
    session: Session, page_id: str, ranges: dict[str, list[float]], user_id: int
) -> None:
    page = _browser_page(session, page_id)
    clean = {}
    for key, value in ranges.items():
        if key not in DEFAULT_DELAYS:
            raise FbwebError(f"Unknown delay: {key}.")
        low, high = (float(v) for v in value)
        top = MAX_DELAY if key in LONG_DELAYS else MAX_ACTION_DELAY
        if not 0 <= low <= high <= top:
            raise FbwebError(f"Each range needs 0 ≤ from ≤ to ≤ {top:g} seconds ({key}).")
        clean[key] = [low, high]
    page.fbweb_delays = clean or None
    _audit(session, user_id, "fbweb_delays", page_id)


def _in_use(page: Page | None) -> bool:
    return page is not None and page.status == "active" and page.channel == "fbweb"


def _browser_page(session: Session, page_id: str) -> Page:
    page = session.get(Page, page_id, with_for_update=True)
    if not _in_use(page):
        raise FbwebError("Not a browser Page.")
    return page


def _audit(session: Session, user_id: int, action: str, page_id: str) -> None:
    session.add(AuditLog(actor_id=user_id, action=action, target_type="page", target_id=page_id))
