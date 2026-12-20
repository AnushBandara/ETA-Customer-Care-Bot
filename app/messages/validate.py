"""Editor validation for a message version (design §11.1, MSG-CAT-02).

`validate_version` returns a list of plain-language errors; empty means valid. It never
raises on bad input, because the data comes from the dashboard or a YAML file.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from app.messages.media import MAX_FILES
from app.messages.names import MAX_NAME
from app.messages.render import PLACEHOLDER
from app.routing.normalize import normalize

LANGUAGES = ("si", "si-Latn", "en")
MAX_TEXT = 2000  # Meta Send API text limit
MAX_BUTTONS = 13  # Meta quick replies limit
MAX_LABEL = 20  # Meta quick reply title limit
MAX_WINDOW_MIN = 100_000  # a database integer holds more; nobody means more than this
DESCRIPTION = (20, 500)  # required length when the model may choose the message
KEY_RE = re.compile(r"[A-Z][A-Z0-9_]{1,49}")
BUTTON_ID_RE = re.compile(r"[A-Za-z0-9_]{1,50}")
PLACEHOLDER_RE = re.compile(r"\{[^{}]*\}")
URL_RE = re.compile(r"\b[a-z][a-z0-9+.\-]*://[^\s<>\"']+", re.IGNORECASE)
URL_END = ".,;:!?)]}'\""  # sentence punctuation after a link is not part of it
# A host without a scheme, such as bit.ly/x or www.example.com. Messenger turns these into
# links too, so their domain must be allowed like any link's. Emails are not matched.
BARE_HOST_RE = re.compile(
    r"(?<![\w@.-])(?:[a-z0-9-]+\.)+[a-z]{2,}\b(?![@\w-]|\.\w)\S*", re.IGNORECASE
)


@dataclass(frozen=True)
class Trigger:
    phrase: str  # normalized
    language: str | None  # None = any language
    after_key: str | None  # None = any context
    owner: str  # message key


@dataclass(frozen=True)
class Catalog:
    """What a version is checked against. Built from the database by versions.load_catalog."""

    keys: frozenset[str] = frozenset()  # every message of the Page that is not archived
    triggers: tuple[Trigger, ...] = ()  # triggers of enabled messages
    button_ids: Mapping[str, str] = field(default_factory=dict)  # enabled: button id -> owner
    link_domains: frozenset[str] = frozenset()
    languages: tuple[str, ...] = LANGUAGES  # the Page's languages (LANG-04)
    numbered_list: bool = False  # a browser Page: buttons go out as a list in the text


def validate_version(data: Any, key: str, catalog: Catalog) -> list[str]:
    if not isinstance(data, Mapping):
        return ["the message must be a mapping of fields"]
    errors: list[str] = []
    languages = _variants(data.get("variants"), catalog.languages, errors)
    _links(texts(data), catalog.link_domains, errors)
    _buttons(data.get("buttons", []), languages, key, catalog, errors)
    if catalog.numbered_list:
        _list_fits(data, errors)
    _triggers(data.get("triggers", []), key, catalog, errors)
    _description(data.get("description", ""), data.get("model_available", False), errors)
    if not isinstance(data.get("link_message", False), bool):
        errors.append("link_message: true or false")
    if not isinstance(data.get("files_first", False), bool):
        errors.append("files_first: true or false")
    return errors


def texts(data: Mapping) -> list[str]:
    """Every text and no-name text in the version's variants."""
    variants = data.get("variants")
    if not isinstance(variants, Mapping):
        return []
    return [
        t
        for v in variants.values()
        if isinstance(v, Mapping)
        for t in (v.get("text"), v.get("text_no_name"))
        if isinstance(t, str)
    ]


def links(data: Mapping) -> list[str]:
    """The links in the version's texts, in order, without duplicates; a host written
    without a scheme is kept as written."""
    return list(dict.fromkeys(url for t in texts(data) for url in _urls(t) + _bare(t)))


def _urls(text: str) -> list[str]:
    return [url.rstrip(URL_END) for url in URL_RE.findall(text)]


def _bare(text: str) -> list[str]:
    return [bare.rstrip(URL_END) for bare in BARE_HOST_RE.findall(URL_RE.sub(" ", text))]


def _allowed(host: str, domains: frozenset[str]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def _variants(variants: Any, allowed: tuple[str, ...], errors: list[str]) -> list[str]:
    """Check the variants and return the languages that have text or files (§27)."""
    names = ", ".join(allowed)
    if not isinstance(variants, Mapping):
        errors.append(f"variants: add text or a file for at least one of {names}")
        return []
    languages = []
    for lang, variant in variants.items():
        where = f"variants.{lang}"
        if lang not in allowed:
            errors.append(f"{where}: not a language of this Page (use {names})")
            continue
        if not isinstance(variant, Mapping):
            errors.append(f"{where}: needs a text or a file")
            continue
        has_files = _files(variant.get("files"), where, errors)
        text = variant.get("text")
        if text is None and has_files:
            languages.append(lang)  # files only (MSG-CAT-04)
            if variant.get("text_no_name") is not None:
                errors.append(f"{where}.text_no_name: only with a text")
            continue
        if not isinstance(text, str):
            errors.append(f"{where}: needs a text or a file")
            continue
        if not text.strip():
            if has_files:
                languages.append(lang)
            else:
                errors.append(f"{where}.text: empty")
            continue
        languages.append(lang)
        _text(text, f"{where}.text", errors, allow_name=True)
        no_name = variant.get("text_no_name")
        if PLACEHOLDER in text:
            if not isinstance(no_name, str) or not no_name.strip():
                errors.append(
                    f"{where}.text_no_name: required, because the text uses {PLACEHOLDER}"
                )
                continue
        elif no_name is None:
            continue
        if not isinstance(no_name, str) or not no_name.strip():
            errors.append(f"{where}.text_no_name: empty")
        else:
            _text(no_name, f"{where}.text_no_name", errors, allow_name=False)
    if not languages and not errors:
        errors.append(f"variants: add text or a file for at least one of {names}")
    return languages


def _files(files: Any, where: str, errors: list[str]) -> bool:
    """Check a variant's file list (stored media ids). True if it has any files."""
    if files is None:
        return False
    if not isinstance(files, list) or not all(
        isinstance(f, int) and not isinstance(f, bool) for f in files
    ):
        errors.append(f"{where}.files: must be a list of stored files")
        return False
    if len(files) > MAX_FILES:
        errors.append(f"{where}.files: at most {MAX_FILES}")
    if len(set(files)) != len(files):
        errors.append(f"{where}.files: the same file twice")
    return bool(files)


def _text(text: str, where: str, errors: list[str], allow_name: bool) -> None:
    for placeholder in PLACEHOLDER_RE.findall(text):
        if placeholder != PLACEHOLDER or not allow_name:
            errors.append(f"{where}: placeholder {placeholder} is not allowed")
    # The longest name that can be inserted must still fit Meta's limit.
    longest = len(text) + text.count(PLACEHOLDER) * (MAX_NAME - len(PLACEHOLDER))
    if longest > MAX_TEXT:
        errors.append(f"{where}: over {MAX_TEXT:,} characters (with a {MAX_NAME}-letter name)")


def _list_fits(data: Mapping, errors: list[str]) -> None:
    """On a browser Page the buttons follow the text as a numbered list (design §33), so
    text, list, and the longest name must fit together."""
    buttons, variants = data.get("buttons") or [], data.get("variants")
    if not isinstance(buttons, list) or not isinstance(variants, Mapping):
        return  # already reported
    for lang, variant in variants.items():
        if not isinstance(variant, Mapping):
            continue
        labels = [
            b["labels"][lang] for b in buttons
            if isinstance(b, Mapping) and isinstance(b.get("labels"), Mapping)
            and isinstance(b["labels"].get(lang), str) and b["labels"][lang]
        ]  # fmt: skip
        if not labels:
            continue
        listed = len("\n\n" + "\n".join(f"{n}. {label}" for n, label in enumerate(labels, 1)))
        for name in ("text", "text_no_name"):
            text = variant.get(name)
            if not isinstance(text, str) or not text.strip():
                continue  # a files-only variant sends the list as its own bubble
            longest = len(text) + text.count(PLACEHOLDER) * (MAX_NAME - len(PLACEHOLDER))
            if longest + listed > MAX_TEXT:
                errors.append(
                    f"variants.{lang}.{name}: over {MAX_TEXT:,} characters with the numbered "
                    "button list"
                )


def _links(all_texts: list[str], domains: frozenset[str], errors: list[str]) -> None:
    for text in all_texts:
        for url in _urls(text):
            parts = urlsplit(url)
            host = (parts.hostname or "").lower()
            if parts.scheme.lower() != "https":
                errors.append(f"link {url}: must start with https://")
            elif not _allowed(host, domains):
                errors.append(f"link {url}: domain {host or '?'} is not in the allowed list")
        for bare in _bare(text):  # as the client writes them, e.g. www.example.com
            host = (urlsplit(f"https://{bare}").hostname or "").lower()
            if not _allowed(host, domains):
                errors.append(f"link {bare}: domain {host or '?'} is not in the allowed list")


def _buttons(buttons: Any, languages: list[str], key: str, catalog: Catalog, errors: list[str]):
    if not isinstance(buttons, list):
        errors.append("buttons: must be a list")
        return
    if len(buttons) > MAX_BUTTONS:
        errors.append(f"buttons: at most {MAX_BUTTONS}")
    seen = set()
    for n, button in enumerate(buttons, 1):
        where = f"buttons[{n}]"
        if not isinstance(button, Mapping):
            errors.append(f"{where}: must be a mapping")
            continue
        button_id = button.get("button_id")
        if not isinstance(button_id, str) or not BUTTON_ID_RE.fullmatch(button_id):
            errors.append(f"{where}.button_id: 1-50 letters, digits, or _")
        elif button_id in seen:
            errors.append(f"{where}.button_id: {button_id} is used twice")
        elif catalog.button_ids.get(button_id, key) != key:
            owner = catalog.button_ids[button_id]
            errors.append(f"{where}.button_id: {button_id} is used by enabled message {owner}")
        if isinstance(button_id, str):
            seen.add(button_id)
        labels = button.get("labels")
        if not isinstance(labels, Mapping):
            labels = {}
        for lang in languages:
            label = labels.get(lang)
            if not isinstance(label, str) or not 1 <= len(label.strip()) <= MAX_LABEL:
                errors.append(f"{where}.labels.{lang}: 1-{MAX_LABEL} characters")
        target = button.get("target_key")
        if not isinstance(target, str) or target not in catalog.keys:
            errors.append(f"{where}.target_key: no message {target}")


def _triggers(triggers: Any, key: str, catalog: Catalog, errors: list[str]) -> None:
    if not isinstance(triggers, list):
        errors.append("triggers: must be a list")
        return
    seen: dict[tuple, int] = {}
    for n, trigger in enumerate(triggers, 1):
        where = f"triggers[{n}]"
        if not isinstance(trigger, Mapping):
            errors.append(f"{where}: must be a mapping")
            continue
        phrase = trigger.get("phrase")
        normalized = normalize(phrase) if isinstance(phrase, str) else ""
        if not normalized:
            errors.append(f"{where}.phrase: empty after normalization")
        language = trigger.get("language")
        if language is not None and language not in catalog.languages:
            names = ", ".join(catalog.languages)
            errors.append(f"{where}.language: use {names}, or leave empty for any")
        after = trigger.get("after_key")
        if after is not None and (not isinstance(after, str) or after not in catalog.keys):
            errors.append(f"{where}.after_key: no message {after}")
        window = trigger.get("window_min")
        if window is not None:
            if (
                isinstance(window, bool)
                or not isinstance(window, int)
                or not 1 <= window <= MAX_WINDOW_MIN
            ):
                errors.append(
                    f"{where}.window_min: a whole number of minutes, 1 to {MAX_WINDOW_MIN}"
                )
            elif after is None:
                errors.append(f"{where}.window_min: needs an after_key")
        if not normalized:
            continue
        # Stored as one lookup row: a second one with another window would be lost silently.
        same = (normalized, language, after)
        if isinstance(after, str | None) and same in seen:
            errors.append(
                f"{where}: the same phrase, language, and context as triggers[{seen[same]}]"
            )
        elif isinstance(after, str | None):
            seen[same] = n
        for other in catalog.triggers:
            if other.owner != key and _overlaps(other, normalized, language, after):
                errors.append(
                    f'{where}: "{normalized}" already triggers enabled message {other.owner}'
                )


def _overlaps(other: Trigger, phrase: str, language: str | None, after: str | None) -> bool:
    # None means "any", so it overlaps everything: both triggers could match one message.
    return (
        other.phrase == phrase
        and (other.language is None or language is None or other.language == language)
        and (other.after_key is None or after is None or other.after_key == after)
    )


def _description(description: Any, model_available: Any, errors: list[str]) -> None:
    if not isinstance(model_available, bool):
        errors.append("model_available: true or false")
    if not isinstance(description, str):
        errors.append("description: must be text")
        return
    low, high = DESCRIPTION
    if model_available is True and not low <= len(description.strip()) <= high:
        errors.append(f"description: {low}-{high} characters when the model may choose it")
    elif len(description) > high:
        errors.append(f"description: at most {high} characters")
