"""Rank Latin-script tokens from the Page export as Singlish candidates (plan S7.2).

Local only. Run with:  uv run --locked python -I scripts/mine_singlish.py

Reads Data/ (personal data) and writes only token counts to
eval/data/singlish_candidates.txt, which git ignores. It never prints message text.
Tokens that appear in any participant or sender name are dropped, so names never reach the
candidate list. Common English words (wordfreq top 5,000) and tokens used in fewer than five
threads are dropped too.
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

from wordfreq import top_n_list

ROOT = Path(__file__).resolve().parents[1]
MESSAGES = ROOT / "Data" / "this_profile's_activity_across_facebook" / "messages"
OUT = ROOT / "eval" / "data" / "singlish_candidates.txt"
TOKEN = re.compile(r"[a-z]{2,}")
URL = re.compile(r"\S+://\S+|www\.\S+")


def fix(text: str) -> str:
    """The export stores UTF-8 read as Latin-1 (CLAUDE.md)."""
    try:
        return text.encode("latin1").decode("utf8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def main() -> int:
    files = sorted(MESSAGES.glob("*/*/message_*.json"))
    if not files:
        print("no message files found", file=sys.stderr)
        return 1
    counts: Counter[str] = Counter()
    threads: Counter[str] = Counter()  # how many threads use the token
    names: set[str] = set()
    by_thread: dict[Path, set[str]] = {}  # a long thread is split into several files
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        for person in data.get("participants", []):
            names.update(TOKEN.findall(fix(person.get("name", "")).lower()))
        seen = by_thread.setdefault(path.parent, set())
        for message in data.get("messages", []):
            names.update(TOKEN.findall(fix(message.get("sender_name", "")).lower()))
            text = URL.sub(" ", fix(message.get("content", "")).lower())
            tokens = TOKEN.findall(text)
            counts.update(tokens)
            seen.update(tokens)
    for seen in by_thread.values():
        threads.update(seen)
    english = set(top_n_list("en", 5000))
    kept = [
        (token, n, threads[token])
        for token, n in counts.most_common()
        if token not in names and token not in english and threads[token] >= 5
    ]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        "# token count threads (no names, no common English; local only, never commit)\n"
        + "".join(f"{t} {n} {k}\n" for t, n, k in kept),
        encoding="utf-8",
    )
    where = OUT.relative_to(ROOT)
    print(f"{len(files)} files, {len(by_thread)} threads, {len(kept)} candidates -> {where}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
