"""What the bridge read in one chat, as events for the ingest (design §33, plan §4.2, §4.3).

The bridge sends the chat's id and name and the bubbles it has not sent before. Each bubble
carries Meta's message id (`mid.$…`), so a resend saves nothing twice. A bubble the bridge
typed itself is marked `from_bot`; any other outgoing bubble is staff (a takeover).
"""

from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field

from app.meta.parse import NormalizedEvent

MAX_TEXT = 5000


class Bubble(BaseModel):
    mid: str = Field(max_length=200)
    dir: str  # in or out
    text: str = Field(default="", max_length=MAX_TEXT)
    attach: list[str] = Field(default_factory=list, max_length=10)
    from_bot: bool = False


class ChatRead(BaseModel):
    psid: str = Field(min_length=1, max_length=64)
    name: str = Field(default="", max_length=200)
    bubbles: list[Bubble] = Field(max_length=50)


def to_events(page_id: str, chat: ChatRead, now: datetime | None = None) -> list[NormalizedEvent]:
    """The bubbles as events, in order. A bubble without a real Meta id is skipped: the
    bridge sends it again once it has one (S30.1 check 4)."""
    now = now or datetime.now(UTC)
    first_name = chat.name.split()[0] if chat.name.split() else None
    events = []
    for n, bubble in enumerate(chat.bubbles):
        if not bubble.mid.startswith("mid.") or bubble.dir not in ("in", "out"):
            continue
        common = {
            "page_id": page_id,
            "psid": chat.psid,
            "source_key": f"web:{bubble.mid}",
            "mid": bubble.mid,
            # The screen shows no exact time per bubble: the time read keeps their order.
            "meta_ts": now + timedelta(microseconds=n),
            "text": bubble.text or None,
        }
        if bubble.dir == "out":
            kind = "echo_bot" if bubble.from_bot else "echo_staff"
            events.append(NormalizedEvent(kind=kind, direction="out", actionable=False, **common))
        elif bubble.attach or not bubble.text.strip():
            types = [t[:30] for t in bubble.attach] or ["unknown"]
            events.append(NormalizedEvent(
                kind="attachment", direction="in", actionable=True, attachment_types=types,
                first_name=first_name, **common,
            ))  # fmt: skip
        else:
            events.append(NormalizedEvent(
                kind="text", direction="in", actionable=True, first_name=first_name, **common
            ))  # fmt: skip
    return events
