"""Turn the Facebook Page export into anonymized evaluation turns (design §20, EVAL-01).

    python -I eval/prepare.py "Data/this_profile's_activity_across_facebook/messages" eval/data

Standard library only, so it runs isolated (`python -I`), as the data rules require. It
reads the export, fixes its encoding (UTF-8 read as Latin-1), sorts each thread by time,
keeps only the type of any media, and removes participant names, phone numbers, email
addresses, and links. Each thread gets a random id that stays the same between runs (an
HMAC with a secret salt kept next to the output), and whole threads go to `tune` or
`heldout` by a hash of that id. The dominant opening question is tagged `opener`.

One line per actionable turn goes to `<out>/turns.jsonl`: the customer's last message
before the Page answered (earlier messages of the burst are context), and the Page's
answer (`reply`, its messages up to the customer's next one), which gives a silver label:
the predefined message the staff actually sent (S21). It prints counts only,
never text. Names that are not participants (a friend mentioned in a message) are not
caught; the reviewer removes any they see. Facebook's own notices (ad replies, call notices,
auto-labels) are dropped.
"""

import argparse
import hashlib
import hmac
import json
import re
import secrets
import sys
import unicodedata
from collections import Counter
from pathlib import Path

PAGE_NAME = "ETA Games"
CONTEXT = 6  # earlier messages kept with each turn
HELDOUT_SHARE = 2  # 1 in 2 threads is held out
MEDIA = {"photos": "image", "videos": "video", "audio_files": "audio", "files": "file",
         "gifs": "gif", "sticker": "sticker", "share": "share"}  # fmt: skip
# Facebook's own words for a media message, not the customer's.
MEDIA_NOTES = ("sent an attachment.", "sent a photo.", "sent a video.", "sent a voice message.")
# Facebook's own notices in the thread, from neither side: dropped.
SYSTEM = re.compile(
    r"replied to an ad\.$|^Auto-label added|^You missed a call from|^You can call .* within the "
    r"next 7 days\.$|^You are responding to a user comment"
)
NOISE = dict.fromkeys((0x200B, 0xFEFF))  # zero-width space and BOM; ZWJ shapes Sinhala
ZERO_WIDTH = dict.fromkeys((0x200B, 0x200C, 0x200D, 0xFEFF))
URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+|\b[\w.-]+\.(?:com|lk|net|org|io|app|me|ly)\b\S*")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Digits only at the edges: numbers are often glued to a word ("0771234567la").
PHONE = re.compile(r"(?<![\d+])\+?\d(?:[\s-]?\d){8,14}(?!\d)")
LATIN = re.compile(r"[A-Za-z]")


def fix(text: str) -> str:
    """The export writes UTF-8 bytes as if they were Latin-1."""
    try:
        text = text.encode("latin1").decode("utf8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass  # already proper text
    return unicodedata.normalize("NFC", text).translate(NOISE)


# Name words that are also everyday words: masking them would corrupt the customer's text.
COMMON = frozenset({"ok", "sri", "mr", "mrs", "miss", "dr", "the", "and", "hi", "boy", "girl"})


def name_tokens(names: list[str]) -> list[str]:
    """Each word of each participant name (3 characters or more, not an everyday word),
    longest first, so 'Kamala' goes before 'Kamal'."""
    tokens = {
        t for name in names for t in re.split(r"[\s.,]+", name)
        if len(t) >= 3 and t.lower() not in COMMON
    }  # fmt: skip
    return sorted(tokens, key=lambda t: (-len(t), t))


def anonymize(text: str, tokens: list[str]) -> str:
    text = EMAIL.sub("<EMAIL>", text)
    text = URL.sub("<URL>", text)
    text = PHONE.sub("<PHONE>", text)
    for token in tokens:
        if LATIN.search(token):
            pattern = rf"(?<![A-Za-z]){re.escape(token)}(?![A-Za-z])"
            text = re.sub(pattern, "<NAME>", text, flags=re.IGNORECASE)
        else:  # Sinhala: suffixes join the name ("<name>ට"), so match it anywhere
            text = text.replace(token, "<NAME>")
    return text


def plain(text: str) -> str:
    """For finding the opener: lower case, no zero-width marks, single spaces."""
    text = " ".join(text.translate(ZERO_WIDTH).lower().split())
    return text.strip(" ?.!")


def thread_id(salt: bytes, folder: str) -> str:
    return hmac.new(salt, folder.encode(), hashlib.sha256).hexdigest()[:16]


def split_of(tid: str) -> str:
    return (
        "heldout" if int(hashlib.sha256(tid.encode()).hexdigest(), 16) % HELDOUT_SHARE else "tune"
    )


def read_thread(files: list[Path]) -> tuple[list[str], list[dict]]:
    """Participant names and messages, oldest first."""
    names: list[str] = []
    messages: list[dict] = []
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        names += [fix(p.get("name", "")) for p in data.get("participants", [])]
        messages += data.get("messages", [])
    messages.sort(key=lambda m: m.get("timestamp_ms", 0))
    return names, messages


def turns_of(names: list[str], messages: list[dict], page: str) -> list[dict]:
    tokens = name_tokens([n for n in names if n != page])
    kept = []
    for m in messages:
        media = [kind for key, kind in MEDIA.items() if m.get(key)]
        text = anonymize(fix(m.get("content", "")), tokens)
        if media and text.endswith(MEDIA_NOTES):
            text = ""
        if SYSTEM.search(text):
            continue
        if text or media:
            kept.append({"from": "page" if fix(m.get("sender_name", "")) == page else "customer",
                         "text": text, "media": media})  # fmt: skip
    turns = []
    for i, m in enumerate(kept):
        next_from = kept[i + 1]["from"] if i + 1 < len(kept) else "page"
        if m["from"] == "customer" and next_from == "page":
            reply = []
            for later in kept[i + 1 :]:
                if later["from"] != "page":
                    break
                reply.append(later["text"])
            turns.append({"text": m["text"], "attachment_types": m["media"] or None,
                          "context": kept[max(0, i - CONTEXT):i],
                          "reply": "\n".join(t for t in reply if t)})  # fmt: skip
    return turns


def prepare(export: Path, out: Path, page: str = PAGE_NAME) -> dict[str, int]:
    out.mkdir(parents=True, exist_ok=True)
    salt_file = out / "salt"
    if not salt_file.exists():
        salt_file.write_text(secrets.token_hex(32))
    salt = bytes.fromhex(salt_file.read_text().strip())
    threads: dict[Path, list[Path]] = {}
    for path in sorted(export.glob("**/message_*.json")):
        threads.setdefault(path.parent, []).append(path)
    rows = []
    for folder, files in threads.items():
        tid = thread_id(salt, folder.name)
        for index, turn in enumerate(turns_of(*read_thread(files), page)):
            rows.append({"thread_id": tid, "turn_index": index, "split": split_of(tid), **turn})
    firsts = Counter(plain(r["text"]) for r in rows if r["turn_index"] == 0 and r["text"])
    opener = firsts.most_common(1)[0][0] if firsts else None
    with (out / "turns.jsonl").open("w", encoding="utf-8") as f:
        for row in rows:
            row["opener"] = opener is not None and plain(row["text"]) == opener
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {
        "threads": len(threads), "turns": len(rows),
        "heldout": sum(r["split"] == "heldout" for r in rows),
        "opener": sum(r["opener"] for r in rows),
        "media": sum(bool(r["attachment_types"]) for r in rows),
    }  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -I eval/prepare.py")
    parser.add_argument("export", type=Path, help="the export's messages folder")
    parser.add_argument("out", type=Path, help="a git-ignored folder, such as eval/data")
    parser.add_argument("--page", default=PAGE_NAME, help="the Page's sender name")
    args = parser.parse_args(argv)
    counts = prepare(args.export, args.out, args.page)
    print(" ".join(f"{k}={v}" for k, v in counts.items()))  # counts only, never text
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
