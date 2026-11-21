"""Render a predefined message for one language and customer (design §11.3, NAME-02, BTN-01).

The name goes only into the rendered text. Never log it or send it to the model.
"""

from dataclasses import dataclass
from typing import Any

from app.messages.names import usable_first_name

PLACEHOLDER = "{first_name}"


class NoVariant(LookupError):
    """The message has neither text nor files for this language (the caller hands off with
    NO_VARIANT)."""


@dataclass(frozen=True)
class Rendered:
    text: str  # "" for a files-only variant (§27)
    used_name: bool
    quick_replies: list[dict[str, str]]
    files: tuple[int, ...] = ()  # media ids, in order
    files_first: bool = False


def render(version: Any, language: str, first_name: str | None) -> Rendered:
    """`version` is a MessageVersion (or anything with `variants` and `buttons`)."""
    variant = version.variants.get(language) or {}
    text, files = variant.get("text") or "", tuple(variant.get("files") or ())
    if not text and not files:
        raise NoVariant(language)
    name = usable_first_name(first_name)
    if PLACEHOLDER not in text:
        rendered, used = text, False
    elif name:
        rendered, used = text.replace(PLACEHOLDER, name), True
    else:
        rendered, used = variant["text_no_name"], False
    quick_replies = [
        {"content_type": "text", "title": b["labels"][language], "payload": f"BTN:{b['button_id']}"}
        for b in version.buttons
        if b["labels"].get(language)
    ]
    return Rendered(
        rendered, used, quick_replies, files, bool(getattr(version, "files_first", False))
    )


def parts(rendered: Rendered, kinds: dict[int, str]) -> list[dict]:
    """The bubbles of a reply with files, in order (§27.4); `kinds` maps media id to kind."""
    text = [{"type": "text", "text": rendered.text}] if rendered.text else []
    files = [{"type": "file", "media_id": i, "kind": kinds[i]} for i in rendered.files]
    return files + text if rendered.files_first else text + files
