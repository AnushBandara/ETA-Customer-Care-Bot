"""Map the approved labels to a Page's labels, when it is connected (design §13.3, §26.3,
LBL-01).

Usage:
  python -m app.tools.labels sync [--page PAGE_ID]   (default: every connected Page)

Lists the Page's custom labels, creates any enabled approved label that is missing, and
stores the Graph ids for that Page. A label no longer on the Page and not created (a disabled
one) is unmapped. Labels are never created during reply processing. Then it catches up for
that Page: open handoffs get HUMAN_NEEDED, in case they opened before the mapping, and syncs
that failed for want of a permission or a label are queued again, for after an admin fixed
the cause.
"""

import argparse
import sys
from typing import Any

import httpx
from sqlalchemy import delete, func, select, update

from app.db.models.conversations import Conversation
from app.db.models.handoffs import ContactLabel, Handoff, LabelDefinition
from app.db.models.pages import Page, PageLabel
from app.db.session import transaction
from app.handoff.handoff import HUMAN_NEEDED
from app.handoff.labels import set_label
from app.meta import errors
from app.meta import graph as meta_graph

MAX_PAGES = 50  # 100 labels a page


class SyncError(RuntimeError):
    pass


def page_labels(page_id: str) -> dict[str, str]:
    """Every custom label on the Page: name -> Graph id."""
    labels: dict[str, str] = {}
    after = None
    for _ in range(MAX_PAGES):
        body = _call(meta_graph.graph(page_id).list_labels, after)
        labels.update({item["page_label_name"]: item["id"] for item in body.get("data", [])})
        paging = body.get("paging") or {}
        after = (paging.get("cursors") or {}).get("after")
        if not after or not paging.get("next"):
            return labels
    raise SyncError("too many label pages")


def sync(page_id: str) -> dict[str, int]:
    with transaction() as session:
        wanted = session.execute(
            select(LabelDefinition.key, LabelDefinition.page_label_name, LabelDefinition.enabled)
        ).all()
    existing = page_labels(page_id)
    ids: dict[str, str] = {}
    created = 0
    for key, name, enabled in wanted:
        if name in existing:
            ids[key] = existing[name]
        elif enabled:  # a disabled label (CONVERTED) is mapped if present, never created
            ids[key] = _call(meta_graph.graph(page_id).create_label, name)["id"]
            created += 1
    with transaction() as session:
        session.execute(delete(PageLabel).where(PageLabel.page_id == page_id))
        session.add_all(
            PageLabel(page_id=page_id, label_key=key, graph_label_id=graph_id)
            for key, graph_id in ids.items()
        )
        session.flush()
        page_convs = select(Conversation.id).where(Conversation.page_id == page_id)
        requeued = session.execute(
            update(ContactLabel)
            .where(
                ContactLabel.sync_status == "failed_permission",
                ContactLabel.conversation_id.in_(page_convs),
            )
            .values(sync_status="pending", attempts=0, last_error=None, updated_at=func.now())
        ).rowcount  # reconcile_labels queues them within a minute
        open_conversations = session.scalars(
            select(Handoff.conversation_id).where(
                Handoff.status == "open", Handoff.conversation_id.in_(page_convs)
            )
        ).all()
        backfilled = sum(
            set_label(session, conv_id, HUMAN_NEEDED, True) is not None
            for conv_id in open_conversations
        )
    return {"mapped": len(ids), "created": created, "backfilled": backfilled, "requeued": requeued}


def _call(method, *args) -> dict[str, Any]:
    try:
        response = method(*args)
    except httpx.HTTPError as exc:
        response = exc
    outcome = errors.classify(response)
    if outcome.kind != errors.OK:
        raise SyncError(f"Graph call failed: {outcome.reason} code={outcome.code}")
    try:
        body = response.json()
    except ValueError as exc:
        raise SyncError("Graph returned no JSON") from exc
    if not isinstance(body, dict):
        raise SyncError("Graph returned an unexpected body")
    return body


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tools.labels")
    command = parser.add_subparsers(dest="command", required=True).add_parser(
        "sync", help="map approved labels to Page labels, creating missing ones"
    )
    command.add_argument("--page", help="one Page ID (default: every connected Page)")
    args = parser.parse_args(argv)
    with transaction() as session:
        pages = [args.page] if args.page else connected(session)
    status = 0
    for page_id in pages:
        try:
            counts = sync(page_id)
        except (SyncError, KeyError) as exc:
            print(f"label sync failed for Page {page_id}: {exc}", file=sys.stderr)
            status = 1
            continue
        print(f"Page {page_id}: " + ", ".join(f"{n} {what}" for what, n in counts.items()))
    return status


def connected(session) -> list[str]:
    return list(session.scalars(select(Page.id).where(Page.status == "active").order_by(Page.id)))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
