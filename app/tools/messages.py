"""Import and export predefined messages as YAML (plan S6.5, B2).

Usage:
  python -m app.tools.messages import seed/messages.yaml --user admin@example.com [--page ID]
  python -m app.tools.messages export [--out FILE] [--page ID]

Messages belong to one Page (design §26). --page defaults to the oldest connected Page.

Format:

  link_domains:              # added to the allowed list; never removed by an import
    - example.com
  messages:
    - key: SEND_LINK         # capitals, digits, _; never changes, never reused
      name: Send the link    # staff-facing
      model_available: false
      description: ""        # 20-500 characters when model_available is true
      link_message: true     # sending it sets the LINK_SENT label and milestone
      variants:              # the Page's languages (si, si-Latn, en by default); at least one
        si:
          text: "..."        # {first_name} is the only placeholder
          text_no_name: "..."  # required when text uses {first_name}
      buttons:               # up to 13 quick replies
        - button_id: REG_STEPS
          labels: {si: "...", si-Latn: "...", en: "..."}  # each variant language, 1-20 chars
          target_key: REGISTRATION_STEPS
      triggers:
        - phrase: "link eka"
          language: si-Latn    # omit for any language
          after_key: OFFER_LINK  # omit for any context
          window_min: 30         # needs after_key

The import goes through the same checks as the dashboard, in one transaction: any error
rolls back the whole file. New messages are created disabled. A message that exists gets a
new version only if its content changed, and its status never changes. A message without
`variants` is created without a version.
"""

import argparse
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models.messages import AllowedLinkDomain, Message, MessageVersion
from app.db.models.users import User
from app.db.session import transaction
from app.messages.validate import validate_version
from app.messages.versions import (
    InvalidMessage,
    as_data,
    clean,
    create_message,
    load_catalog,
    rename,
    save_version,
)
from app.pages import oldest_page

DOMAIN_RE = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)+")


def default_page(session: Session) -> str:
    """The oldest connected Page, for tools run without --page."""
    page_id = oldest_page(session)
    if page_id is None:
        raise InvalidMessage(["no connected Page: add one in the dashboard first"])
    return page_id


def import_messages(
    session: Session, page_id: str, doc: Any, user_id: int, outcomes: dict[str, str] | None = None
) -> dict[str, int]:
    """Load a parsed YAML document into a Page. Returns counts; raises InvalidMessage on any
    error.

    `outcomes`, if given, is filled with what happened to each key: new, changed, or unchanged.
    """
    outcomes = {} if outcomes is None else outcomes
    if not isinstance(doc, Mapping) or not isinstance(doc.get("messages", []), list):
        raise InvalidMessage(["the file needs a `messages:` list"])
    _add_domains(session, doc.get("link_domains") or [])
    items = doc.get("messages") or []
    counts = {"created": 0, "saved": 0, "unchanged": 0}
    errors: list[str] = []
    found: list[tuple[Message, Mapping]] = []
    # Create new messages first, so buttons and triggers may point at any key in the file.
    for n, item in enumerate(items, 1):
        if not isinstance(item, Mapping) or not isinstance(item.get("key"), str):
            errors.append(f"messages[{n}]: needs a key")
            continue
        key = item["key"]
        if any(m.key == key for m, _ in found):
            errors.append(f"{key}: listed twice in the file")
            continue
        message = session.scalar(
            select(Message).where(Message.page_id == page_id, Message.key == key)
        )
        if message is None:
            try:
                message = create_message(session, page_id, key, item.get("name"), user_id)
                counts["created"] += 1
                outcomes[key] = "new"
            except InvalidMessage as exc:
                errors += [f"{key}: {e}" for e in exc.errors]
                continue
        found.append((message, item))
    for message, item in found:
        if "variants" not in item:
            name = item.get("name")
            if (
                isinstance(name, str)
                and message.current_version_id is None
                and (name.strip() != message.name and message.key not in outcomes)
            ):
                try:
                    rename(session, message.id, name, user_id)  # a draft has no version for it
                    outcomes[message.key] = "changed"
                except InvalidMessage as exc:
                    errors += [f"{message.key}: {e}" for e in exc.errors]
            outcomes.setdefault(message.key, "unchanged")
            continue
        fields = ("name", "model_available", "description", "link_message")
        data = {k: item[k] for k in fields if k in item}
        current = session.get(MessageVersion, message.current_version_id or 0)
        data["files_first"] = current.files_first if current is not None else False
        data |= {k: item.get(k) or [] for k in ("buttons", "triggers")}
        data["variants"] = keep_files(session, message, item["variants"])
        if _unchanged(session, message, data):
            counts["unchanged"] += 1
            outcomes.setdefault(message.key, "unchanged")
            continue
        try:
            save_version(session, message.id, data, user_id)
            counts["saved"] += 1
            outcomes.setdefault(message.key, "changed")
        except InvalidMessage as exc:
            errors += [f"{message.key}: {e}" for e in exc.errors]
    if errors:
        raise InvalidMessage(errors)
    return counts


def export_messages(session: Session, page_id: str) -> dict[str, Any]:
    """The Page's messages that are not archived, at their current version, in the import
    format."""
    domains = session.scalars(select(AllowedLinkDomain.domain).order_by(AllowedLinkDomain.domain))
    languages = load_catalog(session, page_id).languages
    out = []
    for message in session.scalars(
        select(Message)
        .where(Message.page_id == page_id, Message.status != "archived")
        .order_by(Message.key)
    ):
        item: dict[str, Any] = {"key": message.key, "name": message.name}
        version = session.get(MessageVersion, message.current_version_id or 0)
        if version is not None:
            data = as_data(message, version)
            shape = clean(data, languages)
            shape.pop("files_first")  # files stay in the dashboard (§27.2)
            for variant in shape["variants"].values():
                variant.pop("files", None)
            shape["variants"] = {k: v for k, v in shape["variants"].items() if v}
            item |= {"model_available": data["model_available"]} | shape
        out.append(item)
    return {"link_domains": list(domains), "messages": out}


def keep_files(session: Session, message: Message, variants: Any) -> Any:
    """The imported variants with the message's current files kept: a YAML or CSV file
    never carries files, which are managed only in the dashboard (§27.2)."""
    version = session.get(MessageVersion, message.current_version_id or 0)
    if version is None or not isinstance(variants, dict):
        return variants
    merged = {k: (dict(v) if isinstance(v, dict) else v) for k, v in variants.items()}
    for lang, current in (version.variants or {}).items():
        files = (current or {}).get("files")
        if not files:
            continue
        target = merged.setdefault(lang, {})
        if isinstance(target, dict):
            target.setdefault("files", files)
    return merged


def _unchanged(session: Session, message: Message, data: dict[str, Any]) -> bool:
    version = session.get(MessageVersion, message.current_version_id or 0)
    catalog = load_catalog(session, message.page_id)
    if version is None or validate_version(data, message.key, catalog):
        return False  # new, or invalid: save_version reports the errors
    current = as_data(message, version)
    name = data.get("name", message.name)
    return (
        clean(data, catalog.languages) == clean(current, catalog.languages)
        and data.get("model_available", False) == current["model_available"]
        and isinstance(name, str)
        and name.strip() == message.name
    )


def _add_domains(session: Session, domains: Any) -> None:
    if not isinstance(domains, list) or not all(
        isinstance(d, str) and DOMAIN_RE.fullmatch(d.lower()) for d in domains
    ):
        raise InvalidMessage(["link_domains: a list of domains such as example.com"])
    if domains:
        session.execute(
            insert(AllowedLinkDomain)
            .values([{"domain": d.lower()} for d in domains])
            .on_conflict_do_nothing()
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tools.messages")
    commands = parser.add_subparsers(dest="command", required=True)
    load = commands.add_parser("import", help="load messages from a YAML file")
    load.add_argument("file", type=Path)
    load.add_argument("--user", required=True, help="email of the admin doing the import")
    dump = commands.add_parser("export", help="write messages as YAML")
    dump.add_argument("--out", type=Path, help="file to write (default: stdout)")
    for command in (load, dump):
        command.add_argument("--page", help="Page ID (default: the oldest connected Page)")
    args = parser.parse_args(argv)

    if args.command == "export":
        try:
            with transaction() as session:
                data = export_messages(session, args.page or default_page(session))
        except InvalidMessage as exc:
            print(*exc.errors, sep="\n", file=sys.stderr)
            return 1
        text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
        if args.out:
            args.out.write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
        return 0

    try:
        doc = yaml.safe_load(args.file.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        print(f"cannot read {args.file}: {exc}", file=sys.stderr)
        return 1
    try:
        with transaction() as session:
            user_id = session.scalar(select(User.id).where(User.email == args.user, User.active))
            if user_id is None:
                raise InvalidMessage([f"no active user {args.user}"])
            counts = import_messages(session, args.page or default_page(session), doc, user_id)
    except InvalidMessage as exc:
        print("nothing imported:", *exc.errors, sep="\n  ", file=sys.stderr)
        return 1
    print(", ".join(f"{n} {what}" for what, n in counts.items()))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
