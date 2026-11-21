"""Push a Page's Get Started button, persistent menu, and ice breakers (design §13.4, §26.5,
BTN-02, LANG-03).

Usage:
  python -m app.tools.messenger_profile push [--page PAGE_ID]   (default: every Page)

The menu has "Talk to a person" (the Page's own label) and one item per language the Page
uses, with that language's menu label. Ice breakers are the Page's own:
  [{"question": "...", "payload": "BTN:<id>" or "GET_STARTED"}]  (default none)
"""

import argparse
import sys
from typing import Any

import httpx
from sqlalchemy import select

from app.db.models.pages import Language, Page
from app.db.session import transaction
from app.meta import errors
from app.meta import graph as meta_graph

MAX_MENU_TITLE = 30  # Meta persistent menu limit
MAX_MENU_ITEMS = 20  # Meta persistent menu limit (call_to_actions)
MAX_QUESTION = 80  # Meta ice breaker limit
MAX_ICE_BREAKERS = 4


class ProfileError(ValueError):
    pass


def build(human_label: Any, languages: list[tuple[str, str]], ice_breakers: Any) -> dict[str, Any]:
    """The Messenger profile body. `languages` is (code, menu label) in the Page's order.
    Raises ProfileError on a bad setting."""
    items = [("human", human_label, "MENU:HUMAN")] + [
        (code, label, f"MENU:LANG:{code}") for code, label in languages
    ]
    if len(items) > MAX_MENU_ITEMS:
        raise ProfileError(f"menu: at most {MAX_MENU_ITEMS - 1} languages")
    for name, title, _ in items:
        if not isinstance(title, str) or not 1 <= len(title) <= MAX_MENU_TITLE:
            raise ProfileError(f"menu label {name}: 1-{MAX_MENU_TITLE} characters")
    menu = [{"type": "postback", "title": title, "payload": payload} for _, title, payload in items]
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


def body_for(session, page: Page) -> dict[str, Any]:
    labels = dict(
        session.execute(
            select(Language.code, Language.menu_label).where(Language.code.in_(page.languages))
        ).all()
    )
    languages = [(code, labels[code]) for code in page.languages if code in labels]
    return build(page.menu_human_label, languages, page.ice_breakers)


def push(page_id: str) -> dict[str, Any]:
    with transaction() as session:
        page = session.get(Page, page_id)
        if page is None or page.status == "removed":
            raise ProfileError(f"no connected Page {page_id}")
        body = body_for(session, page)
    try:
        response = meta_graph.graph(page_id).set_messenger_profile(body)
    except httpx.HTTPError as exc:
        response = exc
    outcome = errors.classify(response)
    if outcome.kind != errors.OK:
        raise ProfileError(f"Graph call failed: {outcome.reason} code={outcome.code}")
    return body


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tools.messenger_profile")
    command = parser.add_subparsers(dest="command", required=True).add_parser(
        "push", help="send Get Started, the persistent menu, and ice breakers to Meta"
    )
    command.add_argument("--page", help="one Page ID (default: every connected Page)")
    args = parser.parse_args(argv)
    with transaction() as session:
        pages = [args.page] if args.page else list(
            session.scalars(select(Page.id).where(Page.status == "active").order_by(Page.id))
        )  # fmt: skip
    status = 0
    for page_id in pages:
        try:
            body = push(page_id)
        except ProfileError as exc:
            print(f"messenger profile push failed for Page {page_id}: {exc}", file=sys.stderr)
            status = 1
            continue
        breakers = sum(len(group["call_to_actions"]) for group in body.get("ice_breakers", []))
        print(f"Page {page_id}: pushed Get Started, the menu, and {breakers} ice breakers")
    return status


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
