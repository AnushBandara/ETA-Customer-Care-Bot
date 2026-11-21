"""Predefined messages as a spreadsheet: CSV export and import (design §11.4, §26.7).

A file holds one Page's messages, and its language columns are that Page's languages (by
default si, si-Latn, and en; an added language such as ta adds ta_text, ta_text_no_name, and
a button label). One row is one message. The file opens in Excel and Google Sheets, and goes
through the same checks as the editor and the YAML import (app.tools.messages), in one
transaction: any error rolls back the whole file.

Columns (the header names; capitals, spaces, and - are ignored):

  key                  required; a new key creates a disabled message
  name                 for staff; blank keeps the current name
  status               written by the export, ignored by the import (an import never
                       enables, disables, or archives)
  model_may_choose     yes or no
  link_message         yes or no
  description          for the model; 20-500 characters when the model may choose it
  <lang>_text          the wording, per Page language (si_text, si_latn_text, en_text, ...);
                       blank removes that language
  <lang>_text_no_name  the wording without {first_name}
  buttons              one per line: button id | target key | a label per Page language,
                       in the Page's order
  triggers             one per line: phrase | language | after key | minutes

A column that is not in the file is left as it is, so a file may hold only `key` and the
columns being changed. A blank cell in a column that is in the file clears it. In `buttons`
and `triggers`, write \\| for a | that belongs to the text and \\\\ for a backslash.
"""

import codecs
import csv
import io
import re
from copy import deepcopy
from typing import Any, NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.messages import Message, MessageVersion
from app.db.models.pages import BUILTIN_LANGUAGES
from app.messages import media
from app.messages.media import all_files, files_of
from app.messages.versions import InvalidMessage, as_data, load_catalog, lock_catalog
from app.tools.messages import import_messages

MAX_BYTES = 500_000
YES, NO = {"yes", "true", "1", "on", "y"}, {"no", "false", "0", "off", "n", ""}
DANGER = "=+-@\t\r"  # a spreadsheet reads a cell starting with one of these as a formula
TRIGGER_FORMAT = '"phrase | language | after key | minutes"'
NOT_UTF8 = (
    "the file is not UTF-8 text. In Excel use Save As > CSV UTF-8; "
    "in Google Sheets use File > Download > Comma-separated values."
)


def prefix(language: str) -> str:
    """The column prefix of a language: si-Latn -> si_latn."""
    return re.sub(r"[\s\-]+", "_", language.lower())


def columns(languages: tuple[str, ...]) -> tuple[str, ...]:
    """The file's columns for a Page with these languages."""
    texts = [
        c for lang in languages for c in (f"{prefix(lang)}_text", f"{prefix(lang)}_text_no_name")
    ]
    return (
        "key", "name", "status", "model_may_choose", "link_message", "description",
        *texts, "buttons", "triggers", "files",
    )  # fmt: skip


COLUMNS = columns(BUILTIN_LANGUAGES)  # a Page with the built-in languages


def button_format(languages: tuple[str, ...]) -> str:
    labels = " | ".join(f"{lang} label" for lang in languages)
    return f'"button id | target key | {labels}"'


class Change(NamedTuple):
    key: str
    outcome: str  # new, changed, or unchanged
    fields: tuple[str, ...]  # what changed, for outcome "changed"


# --- Export --------------------------------------------------------------------------------


def export_csv(session: Session, page_id: str) -> str:
    """The Page's messages that are not archived, at their current version."""
    languages = load_catalog(session, page_id).languages
    names = columns(languages)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(names)
    for message in session.scalars(
        select(Message)
        .where(Message.page_id == page_id, Message.status != "archived")
        .order_by(Message.key)
    ):
        version = session.get(MessageVersion, message.current_version_id or 0)
        row = {"key": message.key, "name": message.name, "status": message.status}
        if version is not None:
            data = as_data(message, version)
            row |= {
                "model_may_choose": "yes" if data["model_available"] else "no",
                "link_message": "yes" if data["link_message"] else "no",
                "description": data["description"],
                "buttons": "\n".join(_button_line(b, languages) for b in data["buttons"]),
                "triggers": "\n".join(_trigger_line(t) for t in data["triggers"]),
            }  # fmt: skip
            for lang, variant in data["variants"].items():
                row[f"{prefix(lang)}_text"] = variant.get("text", "")
                row[f"{prefix(lang)}_text_no_name"] = variant.get("text_no_name", "")
            row["files"] = _files_cell(session, data["variants"])
        writer.writerow(_safe(row.get(column, "")) for column in names)
    return out.getvalue()


def _files_cell(session: Session, variants: dict[str, Any]) -> str:
    """Export only (§11.4): which files each language has, by name. The import ignores it."""
    names = {i: f.original_name for i, f in media.known(session, all_files(variants)).items()}
    return "; ".join(
        f"{lang}: " + ", ".join(names.get(i, f"#{i}") for i in files_of(v))
        for lang, v in variants.items()
        if files_of(v)
    )


def _button_line(button: dict[str, Any], languages: tuple[str, ...]) -> str:
    labels = (button["labels"].get(lang, "") for lang in languages)
    return _join([button["button_id"], button["target_key"], *labels])


def _trigger_line(trigger: dict[str, Any]) -> str:
    window = trigger.get("window_min")
    return _join([
        trigger["phrase"], trigger.get("language") or "", trigger.get("after_key") or "",
        "" if window is None else str(window),
    ])  # fmt: skip


def _join(parts: list[str]) -> str:
    return " | ".join(p.replace("\\", "\\\\").replace("|", "\\|") for p in parts)


def _danger(char: str) -> bool:
    return char != "" and char in DANGER


def _marked(cell: str) -> bool:
    """Would a spreadsheet misread the cell, or does it look like a cell that has the mark?"""
    return _danger(cell[:1]) or (cell[:1] == "'" and _marked(cell[1:]))


def _safe(cell: str) -> str:
    """Stop a spreadsheet from running a cell as a formula, or turning +94... into a number.
    A leading ' marks it; the import takes the mark off again."""
    return "'" + cell if _marked(cell) else cell


def _unsafe(cell: str) -> str:
    return cell[1:] if cell[:1] == "'" and _marked(cell[1:]) else cell


# --- Import --------------------------------------------------------------------------------


def decode(raw: bytes) -> str:
    """The file's text. Excel's "CSV UTF-8" and "Unicode Text" files both work."""
    if len(raw) > MAX_BYTES:
        raise InvalidMessage([f"the file is over {MAX_BYTES // 1000} KB"])
    try:
        if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return raw.decode("utf-16")
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise InvalidMessage([NOT_UTF8]) from None


def import_csv(session: Session, page_id: str, text: str, user_id: int) -> list[Change]:
    """Load the file into a Page. Raises InvalidMessage, naming the row of every problem, on
    any error."""
    lock_catalog(session)  # before reading what the columns not in the file keep
    languages = load_catalog(session, page_id).languages
    present, rows = _read(text, columns(languages))
    items, row_of, before, errors = [], {}, {}, []
    for number, cells in rows:
        key = cells["key"].strip()
        if not key:
            errors.append(f"row {number}: key is empty")
            continue
        row_of.setdefault(key, number)
        message = session.scalar(
            select(Message).where(Message.page_id == page_id, Message.key == key)
        )
        current = None
        if message is not None and message.current_version_id:
            current = as_data(message, session.get(MessageVersion, message.current_version_id))
            before[key] = current
        item, problems = _item(key, cells, present, current, languages)
        errors += [f"row {number} ({key}): {p}" for p in problems]
        items.append(item)
    if errors:
        raise InvalidMessage(errors)
    outcomes: dict[str, str] = {}
    try:
        import_messages(session, page_id, {"messages": items}, user_id, outcomes)
    except InvalidMessage as exc:
        raise InvalidMessage([_with_row(e, row_of) for e in exc.errors]) from None
    return [
        _change(session, page_id, item["key"], outcomes[item["key"]], before, languages)
        for item in items
    ]


def _with_row(error: str, row_of: dict[str, int]) -> str:
    """Every import error starts with its message's key."""
    return next(
        (
            f"row {number} ({key}): {error[len(key) + 2 :]}"
            for key, number in row_of.items()
            if error.startswith(f"{key}: ")
        ),
        error,
    )


def _change(session: Session, page_id: str, key: str, outcome: str, before: dict[str, Any],
            languages: tuple[str, ...]) -> Change:  # fmt: skip
    if outcome != "changed":
        return Change(key, outcome, ())
    message = session.scalar(select(Message).where(Message.page_id == page_id, Message.key == key))
    if key not in before:  # it had no version: the first one, or only a new name
        return Change(key, outcome, ("first version",) if message.current_version_id else ("name",))
    after = as_data(message, session.get(MessageVersion, message.current_version_id))
    return Change(key, outcome, tuple(_diff(before[key], after, languages)))


def _diff(old: dict[str, Any], new: dict[str, Any],
          languages: tuple[str, ...] = BUILTIN_LANGUAGES) -> list[str]:  # fmt: skip
    """Plain names of what differs between two versions' data."""
    out = [
        label
        for field, label in (
            ("name", "name"),
            ("model_available", "model may choose"),
            ("description", "description"),
            ("link_message", "link message"),
        )
        if old[field] != new[field]
    ]
    for lang in languages:
        was, now = old["variants"].get(lang, {}), new["variants"].get(lang, {})
        if was.get("text") != now.get("text"):
            out.append(f"{lang} text")
        if was.get("text_no_name") != now.get("text_no_name"):
            out.append(f"{lang} text without name")
    out += [f for f in ("buttons", "triggers") if old[f] != new[f]]
    return out


def _read(
    text: str, allowed: tuple[str, ...] = COLUMNS
) -> tuple[set[str], list[tuple[int, dict[str, str]]]]:
    """The header's column names, and each row as {column: cell} with its row number."""
    text = text.lstrip("﻿")
    first = re.split(r"[\r\n]", text, maxsplit=1)[0]  # Excel for Mac ends lines with \r only
    # Excel in some countries saves with ; and "Unicode Text" files use tabs.
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=max(",;\t", key=first.count))
    try:
        header = next(reader, None)
        names = [re.sub(r"[\s\-]+", "_", h.strip().lower()) for h in header or []]
        errors = _header_errors(names, allowed)
        if errors:
            raise InvalidMessage(errors)
        rows = []
        for number, record in enumerate(reader, 2):
            if not any(c.strip() for c in record):
                continue  # a blank line, or the empty rows a spreadsheet adds
            if len(record) > len(names) and any(c.strip() for c in record[len(names) :]):
                raise InvalidMessage([f"row {number}: more cells than the header has columns"])
            record = (record + [""] * len(names))[: len(names)]
            if any(c.strip() for n, c in zip(names, record, strict=True) if n == ""):
                raise InvalidMessage([f"row {number}: a cell under a column with no name"])
            cells = [_unsafe(c).replace("\r\n", "\n").replace("\r", "\n") for c in record]
            rows.append((number, dict(zip(names, cells, strict=True))))
    except csv.Error as exc:
        raise InvalidMessage([f"cannot read the file as CSV: {exc}"]) from None
    return set(names) - {""}, rows


def _header_errors(names: list[str], allowed: tuple[str, ...] = COLUMNS) -> list[str]:
    errors = []
    if "key" not in names:
        errors.append('the first row must be the column names, including "key"')
    for name in dict.fromkeys(n for n in names if n and names.count(n) > 1):
        errors.append(f'column "{name}" appears twice')
    unknown = [n for n in dict.fromkeys(names) if n and n not in allowed]
    if unknown and "key" in names:
        errors.append(f"unknown columns: {', '.join(unknown)}. Allowed: {', '.join(allowed)}")
    return errors


def _item(
    key: str, cells: dict[str, str], present: set[str], current: dict[str, Any] | None,
    languages: tuple[str, ...] = BUILTIN_LANGUAGES,
) -> tuple[dict[str, Any], list[str]]:  # fmt: skip
    """One message in the YAML import's shape. Columns not in the file keep their value."""
    problems: list[str] = []
    base = current or {
        "model_available": False, "description": "", "link_message": False,
        "variants": {}, "buttons": [], "triggers": [],
    }  # fmt: skip
    item: dict[str, Any] = {
        "key": key,
        **{f: base[f] for f in ("model_available", "description", "link_message")},
        "buttons": base["buttons"],
        "triggers": base["triggers"],
    }
    if cells.get("name", "").strip():
        item["name"] = cells["name"].strip()
    for column, field in (
        ("model_may_choose", "model_available"),
        ("link_message", "link_message"),
    ):
        if column in present:
            item[field] = _flag(cells[column], column, problems)
    if "description" in present:
        item["description"] = cells["description"]
    variants = deepcopy(base["variants"])
    for lang in languages:
        text_column, plain_column = f"{prefix(lang)}_text", f"{prefix(lang)}_text_no_name"
        if text_column not in present and plain_column not in present:
            continue
        if text_column in present and not cells[text_column].strip():
            if not cells.get(plain_column, "").strip():
                files = files_of(variants.get(lang))
                if files:
                    variants[lang] = {"files": files}  # the files stay (§27.2)
                else:
                    variants.pop(lang, None)  # the text is cleared: the language goes
                continue
        variant = dict(variants.get(lang, {}))
        if text_column in present:
            variant["text"] = cells[text_column]
        if plain_column in present:
            if cells[plain_column].strip():
                variant["text_no_name"] = cells[plain_column]
            else:
                variant.pop("text_no_name", None)
        if not variant.get("text", "").strip() and not variant.get("text_no_name"):
            variants.pop(lang, None)
        else:
            variants[lang] = variant
    if variants or current is not None:
        item["variants"] = variants
    if "buttons" in present:
        item["buttons"] = _buttons(cells["buttons"], languages, problems)
    if "triggers" in present:
        item["triggers"] = _triggers(cells["triggers"], problems)
    if "variants" not in item and (item["buttons"] or item["triggers"]):
        problems.append(
            "write the text, in at least one language, before adding buttons or triggers"
        )
    return item, problems


def _flag(cell: str, column: str, problems: list[str]) -> bool:
    word = cell.strip().lower()
    if word not in YES | NO:
        problems.append(f"{column}: write yes or no")
    return word in YES


def _buttons(cell: str, languages: tuple[str, ...], problems: list[str]) -> list[dict[str, Any]]:
    """One button per line: id | target | a label per Page language, in the Page's order."""
    out = []
    for n, line in enumerate(_lines(cell), 1):
        parts = _split(line)
        if len(parts) != 2 + len(languages):
            problems.append(f"buttons line {n}: use {button_format(languages)}")
            continue
        button_id, target, *labels = parts
        pairs = zip(languages, labels, strict=True)
        out.append({
            "button_id": button_id, "target_key": target,
            "labels": {lang: label for lang, label in pairs if label},
        })  # fmt: skip
    return out


def _triggers(cell: str, problems: list[str]) -> list[dict[str, Any]]:
    out = []
    for n, line in enumerate(_lines(cell), 1):
        parts = _split(line)
        if len(parts) != 4:
            problems.append(f"triggers line {n}: use {TRIGGER_FORMAT}")
            continue
        phrase, language, after, window = parts
        out.append({
            "phrase": phrase, "language": language or None, "after_key": after or None,
            "window_min": _minutes(window),
        })  # fmt: skip
    return out


def _minutes(cell: str) -> int | str | None:
    """A whole number, or the text as it is, which the validator then names (a number with
    many digits stays text: int() would be slow or refuse it)."""
    return int(cell) if cell.isdecimal() and len(cell) < 10 else (cell or None)


def _lines(cell: str) -> list[str]:
    return [line for line in cell.split("\n") if line.strip()]


def _split(line: str) -> list[str]:
    """Split on |, where \\| and \\\\ stand for a | and a \\ inside the text."""
    parts, current, i = [], [], 0
    while i < len(line):
        if line[i] == "\\" and line[i + 1 : i + 2] in ("\\", "|"):
            current.append(line[i + 1])
            i += 2
        elif line[i] == "|":
            parts.append("".join(current).strip())
            current = []
            i += 1
        else:
            current.append(line[i])
            i += 1
    parts.append("".join(current).strip())
    return parts
