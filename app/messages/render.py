"""Render a predefined message for one language and customer (design §11.3, NAME-02, BTN-01).

The name goes only into the rendered text. Never log it or send it to the model.
"""

from dataclasses import dataclass
from typing import Any

from app.messages.names import usable_first_name

PLACEHOLDER = "{first_name}"


class NoVariant(LookupError):
    """The message has no text for this language (the caller hands off with NO_VARIANT)."""


@dataclass(frozen=True)
class Rendered:
    text: str
    used_name: bool
    quick_replies: list[dict[str, str]]


def render(version: Any, language: str, first_name: str | None) -> Rendered:
    """`version` is a MessageVersion (or anything with `variants` and `buttons`)."""
    variant = version.variants.get(language) or {}
    text = variant.get("text")
    if not text:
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
    return Rendered(rendered, used, quick_replies)
