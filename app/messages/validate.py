"""Editor validation for a message version (design §11.1, MSG-CAT-02).

`validate_version` returns a list of plain-language errors; empty means valid. It never
raises on bad input, because the data comes from the dashboard or a YAML file.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from app.messages.names import MAX_NAME
from app.messages.render import PLACEHOLDER
from app.routing.normalize import normalize

LANGUAGES = ("si", "si-Latn", "en")
MAX_TEXT = 2000  # Meta Send API text limit
MAX_BUTTONS = 13  # Meta quick replies limit
MAX_LABEL = 20  # Meta quick reply title limit
DESCRIPTION = (20, 500)  # required length when the model may choose the message
KEY_RE = re.compile(r"[A-Z][A-Z0-9_]{1,49}")
BUTTON_ID_RE = re.compile(r"[A-Za-z0-9_]{1,50}")
PLACEHOLDER_RE = re.compile(r"\{[^{}]*\}")
URL_RE = re.compile(r"\b[a-z][a-z0-9+.\-]*://[^\s<>\"']+", re.IGNORECASE)
BARE_WWW_RE = re.compile(r"(?<![/\w.])www\.\S+", re.IGNORECASE)


@dataclass(frozen=True)
class Trigger:
    phrase: str  # normalized
    language: str | None  # None = any language
    after_key: str | None  # None = any context
    owner: str  # message key


@dataclass(frozen=True)
class Catalog:
    """What a version is checked against. Built from the database by versions.load_catalog."""

    keys: frozenset[str] = frozenset()  # every message that is not archived
    triggers: tuple[Trigger, ...] = ()  # triggers of enabled messages
    button_ids: Mapping[str, str] = field(default_factory=dict)  # enabled: button id -> owner
    link_domains: frozenset[str] = frozenset()


def validate_version(data: Any, key: str, catalog: Catalog) -> list[str]:
    if not isinstance(data, Mapping):
        return ["the message must be a mapping of fields"]
    errors: list[str] = []
    languages = _variants(data.get("variants"), errors)
    _links(texts(data), catalog.link_domains, errors)
    _buttons(data.get("buttons", []), languages, key, catalog, errors)
    _triggers(data.get("triggers", []), key, catalog, errors)
    _description(data.get("description", ""), data.get("model_available", False), errors)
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
    """The URLs in the version's texts, in order, without duplicates."""
    return list(dict.fromkeys(url for t in texts(data) for url in URL_RE.findall(t)))


def _variants(variants: Any, errors: list[str]) -> list[str]:
    """Check the variants and return the languages that have text."""
    if not isinstance(variants, Mapping):
        errors.append("variants: add text for at least one of si, si-Latn, en")
        return []
    languages = []
    for lang, variant in variants.items():
        where = f"variants.{lang}"
        if lang not in LANGUAGES:
            errors.append(f"{where}: unknown language (use si, si-Latn, or en)")
            continue
        if not isinstance(variant, Mapping) or not isinstance(variant.get("text"), str):
            errors.append(f"{where}: needs a text")
            continue
        text = variant["text"]
        if not text.strip():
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
        errors.append("variants: add text for at least one of si, si-Latn, en")
    return languages


def _text(text: str, where: str, errors: list[str], allow_name: bool) -> None:
    for placeholder in PLACEHOLDER_RE.findall(text):
        if placeholder != PLACEHOLDER or not allow_name:
            errors.append(f"{where}: placeholder {placeholder} is not allowed")
    # The longest name that can be inserted must still fit Meta's limit.
    longest = len(text) + text.count(PLACEHOLDER) * (MAX_NAME - len(PLACEHOLDER))
    if longest > MAX_TEXT:
        errors.append(f"{where}: over {MAX_TEXT:,} characters (with a {MAX_NAME}-letter name)")


def _links(all_texts: list[str], domains: frozenset[str], errors: list[str]) -> None:
    for text in all_texts:
        for url in URL_RE.findall(text):
            parts = urlsplit(url)
            host = (parts.hostname or "").lower()
            if parts.scheme.lower() != "https":
                errors.append(f"link {url}: must start with https://")
            elif not any(host == d or host.endswith("." + d) for d in domains):
                errors.append(f"link {url}: domain {host or '?'} is not in the allowed list")
        for bare in BARE_WWW_RE.findall(text):
            errors.append(f"link {bare}: write links in full, starting with https://")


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
        seen.add(button_id)
        labels = button.get("labels")
        if not isinstance(labels, Mapping):
            labels = {}
        for lang in languages:
            label = labels.get(lang)
            if not isinstance(label, str) or not 1 <= len(label.strip()) <= MAX_LABEL:
                errors.append(f"{where}.labels.{lang}: 1-{MAX_LABEL} characters")
        if button.get("target_key") not in catalog.keys:
            errors.append(f"{where}.target_key: no message {button.get('target_key')}")


def _triggers(triggers: Any, key: str, catalog: Catalog, errors: list[str]) -> None:
    if not isinstance(triggers, list):
        errors.append("triggers: must be a list")
        return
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
        if language is not None and language not in LANGUAGES:
            errors.append(f"{where}.language: use si, si-Latn, en, or leave empty for any")
        after = trigger.get("after_key")
        if after is not None and after not in catalog.keys:
            errors.append(f"{where}.after_key: no message {after}")
        window = trigger.get("window_min")
        if window is not None:
            if isinstance(window, bool) or not isinstance(window, int) or window < 1:
                errors.append(f"{where}.window_min: a whole number of minutes, at least 1")
            elif after is None:
                errors.append(f"{where}.window_min: needs an after_key")
        if not normalized:
            continue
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
