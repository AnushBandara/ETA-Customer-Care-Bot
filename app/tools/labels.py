"""Map the approved labels to Page labels, once at setup (design §13.3, LBL-01).

Usage:
  python -m app.tools.labels sync

Lists the Page's custom labels, creates any enabled approved label that is missing, and
stores the Graph ids. A label no longer on the Page and not created (a disabled one) is
unmapped. Labels are never created during reply processing. Then it catches up: open handoffs
get HUMAN_NEEDED, in case they opened before the mapping, and syncs that failed for want of
a permission or a label are queued again, for after an admin fixed the cause.
"""

import argparse
import sys
from typing import Any

import httpx
from sqlalchemy import func, select, update

from app.db.models.handoffs import ContactLabel, Handoff, LabelDefinition
from app.db.session import transaction
from app.handoff.handoff import HUMAN_NEEDED
from app.handoff.labels import set_label
from app.meta import errors
from app.meta import graph as meta_graph

MAX_PAGES = 50  # 100 labels a page


class SyncError(RuntimeError):
    pass


def page_labels() -> dict[str, str]:
    """Every custom label on the Page: name -> Graph id."""
    labels: dict[str, str] = {}
    after = None
    for _ in range(MAX_PAGES):
        body = _call(meta_graph.graph().list_labels, after)
        labels.update({item["page_label_name"]: item["id"] for item in body.get("data", [])})
        paging = body.get("paging") or {}
        after = (paging.get("cursors") or {}).get("after")
        if not after or not paging.get("next"):
            return labels
    raise SyncError("too many label pages")


def sync() -> dict[str, int]:
    with transaction() as session:
        wanted = session.execute(
            select(LabelDefinition.key, LabelDefinition.page_label_name, LabelDefinition.enabled)
        ).all()
    existing = page_labels()
    ids: dict[str, str] = {}
    created = 0
    for key, name, enabled in wanted:
        if name in existing:
            ids[key] = existing[name]
        elif enabled:  # a disabled label (CONVERTED) is mapped if present, never created
            ids[key] = _call(meta_graph.graph().create_label, name)["id"]
            created += 1
    with transaction() as session:
        for key, *_ in wanted:
            session.get(LabelDefinition, key).graph_label_id = ids.get(key)
        session.flush()
        requeued = session.execute(
            update(ContactLabel)
            .where(ContactLabel.sync_status == "failed_permission")
            .values(sync_status="pending", attempts=0, last_error=None, updated_at=func.now())
        ).rowcount  # reconcile_labels queues them within a minute
        open_conversations = session.scalars(
            select(Handoff.conversation_id).where(Handoff.status == "open")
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
    parser.add_subparsers(dest="command", required=True).add_parser(
        "sync", help="map approved labels to Page labels, creating missing ones"
    )
    parser.parse_args(argv)
    try:
        counts = sync()
    except (SyncError, KeyError) as exc:
        print(f"label sync failed: {exc}", file=sys.stderr)
        return 1
    print(", ".join(f"{n} {what}" for what, n in counts.items()))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
