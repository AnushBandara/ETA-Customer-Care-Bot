"""Push the Get Started button, persistent menu, and ice breakers (design §13.4, BTN-02).

Usage:
  python -m app.tools.messenger_profile push

Labels and ice breakers come from settings:
  menu_labels   {"human": ..., "si": ..., "si-Latn": ..., "en": ...}  (defaults below)
  ice_breakers  [{"question": "...", "payload": "BTN:<id>" or "GET_STARTED"}]  (default none)
"""

import argparse
import sys
from typing import Any

import httpx

from app.db.session import transaction
from app.db.settings import get_setting
from app.meta import errors
from app.meta import graph as meta_graph

DEFAULT_MENU_LABELS = {
    "human": "Talk to a person",
    "si": "සිංහල",
    "si-Latn": "Singlish",
    "en": "English",
}
MAX_MENU_TITLE = 30  # Meta persistent menu limit
MAX_QUESTION = 80  # Meta ice breaker limit
MAX_ICE_BREAKERS = 4


class ProfileError(ValueError):
    pass


def build(menu_labels: Any, ice_breakers: Any) -> dict[str, Any]:
    """The Messenger profile body. Raises ProfileError on a bad setting."""
    labels = {**DEFAULT_MENU_LABELS, **(menu_labels if isinstance(menu_labels, dict) else {})}
    for name, title in labels.items():
        if not isinstance(title, str) or not 1 <= len(title) <= MAX_MENU_TITLE:
            raise ProfileError(f"menu_labels.{name}: 1-{MAX_MENU_TITLE} characters")
    menu = [{"type": "postback", "title": labels["human"], "payload": "MENU:HUMAN"}] + [
        {"type": "postback", "title": labels[lang], "payload": f"MENU:LANG:{lang}"}
        for lang in ("si", "si-Latn", "en")
    ]
    body: dict[str, Any] = {
        "get_started": {"payload": "GET_STARTED"},  # required for a persistent menu
        "persistent_menu": [
            {"locale": "default", "composer_input_disabled": False, "call_to_actions": menu}
        ],
    }
    breakers = ice_breakers or []
    if not isinstance(breakers, list) or len(breakers) > MAX_ICE_BREAKERS:
        raise ProfileError(f"ice_breakers: a list of at most {MAX_ICE_BREAKERS}")
    for n, item in enumerate(breakers, 1):
        question = item.get("question") if isinstance(item, dict) else None
        payload = item.get("payload") if isinstance(item, dict) else None
        if not isinstance(question, str) or not 1 <= len(question) <= MAX_QUESTION:
            raise ProfileError(f"ice_breakers[{n}].question: 1-{MAX_QUESTION} characters")
        if not isinstance(payload, str) or not (
            payload.startswith("BTN:") or payload == "GET_STARTED"
        ):
            raise ProfileError(f"ice_breakers[{n}].payload: BTN:<id> or GET_STARTED")
    if breakers:
        actions = [{"question": b["question"], "payload": b["payload"]} for b in breakers]
        body["ice_breakers"] = [{"locale": "default", "call_to_actions": actions}]
    return body


def push() -> dict[str, Any]:
    with transaction() as session:
        body = build(get_setting(session, "menu_labels"), get_setting(session, "ice_breakers"))
    try:
        response = meta_graph.graph().set_messenger_profile(body)
    except httpx.HTTPError as exc:
        response = exc
    outcome = errors.classify(response)
    if outcome.kind != errors.OK:
        raise ProfileError(f"Graph call failed: {outcome.reason} code={outcome.code}")
    return body


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tools.messenger_profile")
    parser.add_subparsers(dest="command", required=True).add_parser(
        "push", help="send Get Started, the persistent menu, and ice breakers to Meta"
    )
    parser.parse_args(argv)
    try:
        body = push()
    except ProfileError as exc:
        print(f"messenger profile push failed: {exc}", file=sys.stderr)
        return 1
    breakers = body.get("ice_breakers", [{"call_to_actions": []}])[0]["call_to_actions"]
    print(f"pushed Get Started, the persistent menu, and {len(breakers)} ice breakers")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
