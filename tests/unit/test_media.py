"""File checks and bubble order for files in messages (design §27, MSG-CAT-04)."""

from types import SimpleNamespace

import pytest

from app.db.models.media import MAX_BYTES
from app.messages import media
from app.messages.render import NoVariant, parts, render
from app.messages.validate import Catalog, validate_version


@pytest.mark.parametrize(
    ("data", "found"),
    [
        (b"\xff\xd8\xff\xe0rest", media.JPEG),
        (b"\x89PNG\r\n\x1a\nrest", media.PNG),
        (b"GIF89arest", media.GIF),
        (b"GIF87arest", media.GIF),
        (b"\x00\x00\x00\x18ftypisomrest", media.MP4),
        (b"\x00\x00\x00\x1cftypM4A rest", media.M4A),
        (b"ID3\x04rest", media.MP3),
        (b"\xff\xfb\x90\x00rest", media.MP3),  # an MPEG layer III frame, no tag
    ],
)
def test_sniff_known_types(data, found):
    assert media.sniff(data) == found


@pytest.mark.parametrize(
    "data",
    [b"<svg xmlns='http://www.w3.org/2000/svg'>", b"<html><script>", b"%PDF-1.7", b"MZ\x90",
     b"\xff\xfe", b"plain text", b"",
     b"\x00\x00\x00\x18ftypheic", b"\x00\x00\x00\x1cftypavif", b"\x00\x00\x00\x14ftypqt  "],
)  # fmt: skip
def test_sniff_refuses_everything_else(data):
    assert media.sniff(data) is None


def test_check_names_the_problem():
    with pytest.raises(media.BadFile, match="empty"):
        media.check("a.jpg", b"")
    with pytest.raises(media.BadFile, match="over 25 MB"):
        media.check("big.mp4", b"\x00" * (MAX_BYTES + 1))
    with pytest.raises(media.BadFile, match="photo.jpg: not a JPEG"):
        media.check("photo.jpg", b"<html>")  # a renamed page is not a picture
    assert media.check("ok.png", b"\x89PNG\r\n\x1a\n").kind == "image"


def test_file_lists_from_variants():
    variants = {"si": {"text": "x", "files": [3, 1]}, "en": {"files": [1, 2]}, "x": "bad"}
    assert media.files_of(variants["si"]) == [3, 1]
    assert media.files_of({"text": "x"}) == [] and media.files_of(None) == []
    assert media.all_files(variants) == [3, 1, 2]
    assert media.all_files(None) == []


def version(variants, files_first=False):
    return SimpleNamespace(variants=variants, buttons=[], files_first=files_first)


def test_render_and_parts_order():
    v = version({"en": {"text": "Watch", "files": [7, 8]}})
    rendered = render(v, "en", None)
    assert (rendered.text, rendered.files, rendered.files_first) == ("Watch", (7, 8), False)
    kinds = {7: "image", 8: "audio"}
    assert [p["type"] for p in parts(rendered, kinds)] == ["text", "file", "file"]
    first = render(version({"en": {"text": "Watch", "files": [7]}}, True), "en", None)
    assert parts(first, kinds) == [
        {"type": "file", "media_id": 7, "kind": "image"}, {"type": "text", "text": "Watch"},
    ]  # fmt: skip
    only = render(version({"en": {"files": [8]}}), "en", None)
    assert only.text == "" and parts(only, kinds) == [
        {"type": "file", "media_id": 8, "kind": "audio"}
    ]
    with pytest.raises(NoVariant):
        render(version({"en": {"files": []}}), "en", None)


CATALOG = Catalog(languages=("si", "en"))


def check(variants, **extra):
    return validate_version({"description": "", "variants": variants, **extra}, "K", CATALOG)


def test_validate_files_only_and_with_text():
    assert check({"en": {"files": [1]}}) == []
    assert check({"en": {"text": "Hi", "files": [1, 2, 3]}}) == []
    assert check({"en": {"text": "", "files": [1]}}) == []  # blank text with files: files only
    assert check({"en": {"text": "Hi"}}, files_first=True) == []


@pytest.mark.parametrize(
    ("variants", "extra", "error"),
    [
        ({"en": {"files": [1, 2, 3, 4]}}, {}, "at most 3"),
        ({"en": {"files": [1, 1]}}, {}, "the same file twice"),
        ({"en": {"files": ["1"]}}, {}, "list of stored files"),
        ({"en": {"files": [True]}}, {}, "list of stored files"),
        ({"en": {"files": "1"}}, {}, "list of stored files"),
        ({"en": {"files": []}}, {}, "needs a text or a file"),
        ({"en": {"files": [1], "text_no_name": "x"}}, {}, "only with a text"),
        ({"en": {"text": "Hi"}}, {"files_first": "yes"}, "files_first: true or false"),
        ({}, {}, "add text or a file"),
    ],
)
def test_validate_file_errors(variants, extra, error):
    assert any(error in e for e in check(variants, **extra)), check(variants, **extra)
