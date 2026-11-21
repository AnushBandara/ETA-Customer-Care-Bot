"""Replace the sensitive-term list from a YAML file (plan B2.4, design §9.3).

Usage:
  python -m app.tools.sensitive import seed/sensitive_terms.yaml --user admin@example.com

Format:

  topics:
    human:                 # HUMAN_REQUESTED; every other topic is SENSITIVE_TOPIC
      any: [admin, agent]  # any, si, si-Latn, or en
      si: [...]

The whole file is checked first and replaces the list in one transaction, audited. Terms
are stored normalized, as the dashboard stores them, and duplicates are dropped. Staff can
still add and remove single terms in Settings afterwards.
"""

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.dashboard.common import audit
from app.dashboard.settings_ui import MAX_TERM
from app.db.models.messages import SensitiveTerm
from app.db.models.users import User
from app.db.session import transaction
from app.messages.validate import LANGUAGES
from app.pages import language_codes
from app.routing.normalize import normalize
from app.routing.sensitive import HUMAN

TOPIC_RE = re.compile(r"[a-z][a-z_]{1,39}")
ANY = "any"


class InvalidTerms(ValueError):
    pass


def parse(doc: Any, languages: tuple[str, ...] | list[str] = LANGUAGES) -> list[dict]:
    """Rows to store. Raises InvalidTerms listing every problem. `languages` are the codes
    in the shared language list (LANG-04)."""
    topics = doc.get("topics") if isinstance(doc, dict) else None
    if not isinstance(topics, dict) or not topics:
        raise InvalidTerms("the file needs a `topics` mapping")
    if HUMAN not in topics:
        raise InvalidTerms(f"topic `{HUMAN}` is required: it routes requests for a person")
    rows: dict[tuple[str, str], dict] = {}
    problems = []
    for topic, by_language in topics.items():
        if not isinstance(topic, str) or not TOPIC_RE.fullmatch(topic):
            problems.append(f"{topic!r}: a topic is lowercase letters and _")
            continue
        if not isinstance(by_language, dict):
            problems.append(f"{topic}: list terms under any or a language code")
            continue
        for language, terms in by_language.items():
            if language != ANY and language not in languages:
                problems.append(f"{topic}.{language}: not any or one of {', '.join(languages)}")
                continue
            for term in terms if isinstance(terms, list) else [terms]:
                normalized = normalize(term) if isinstance(term, str) else ""
                if not normalized or len(normalized) > MAX_TERM:
                    problems.append(f"{topic}.{language}: {term!r} is empty or too long")
                    continue
                rows.setdefault((normalized, topic), {
                    "normalized_term": normalized, "topic": topic,
                    "language": None if language == ANY else language,
                })  # fmt: skip
    if problems:
        raise InvalidTerms("\n".join(problems))
    return list(rows.values())


def import_terms(session: Session, doc: Any, user_id: int) -> int:
    rows = parse(doc, language_codes(session))
    removed = session.execute(delete(SensitiveTerm)).rowcount
    session.add_all(SensitiveTerm(**row) for row in rows)
    audit(session, user_id, "terms_import", "sensitive_term", "all",
          {"removed": removed, "added": len(rows)})  # fmt: skip
    return len(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tools.sensitive")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("import", help="replace the list from a YAML file")
    command.add_argument("file", type=Path)
    command.add_argument("--user", required=True, help="email of the admin doing it")
    args = parser.parse_args(argv)
    try:
        doc = yaml.safe_load(args.file.read_text(encoding="utf-8"))
        with transaction() as session:
            user = session.scalar(select(User.id).where(User.email == args.user.strip().lower()))
            if user is None:
                raise InvalidTerms(f"no user {args.user}")
            count = import_terms(session, doc, user)
    except (InvalidTerms, OSError, yaml.YAMLError) as exc:
        print(f"Nothing imported: {exc}", file=sys.stderr)
        return 1
    print(f"Imported {count} sensitive terms; the old list is replaced.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
