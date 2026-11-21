"""The spreadsheet helpers for messages: cells, splitting, reading, and building a message from
a row (design §11.4). The database parts are in tests/integration/test_messages_csv.py."""

import codecs

import pytest

from app.messages.versions import InvalidMessage
from app.tools import messages_csv as sheet
from app.tools.messages_csv import COLUMNS


def blank(**cells) -> dict[str, str]:
    return {column: "" for column in COLUMNS} | cells


def problems_of(call) -> list[str]:
    with pytest.raises(InvalidMessage) as caught:
        call()
    return caught.value.errors


# --- Cells -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cell",
    [
        "plain",
        "",
        "'plain",
        "=1+1",
        "+94 77 123 4567",
        "-x",
        "@name",
        "'=x",
        "''=x",
        "'",
        "''",
        "\tx",
    ],
)
def test_a_cell_survives_the_formula_guard_unchanged(cell):
    assert sheet._unsafe(sheet._safe(cell)) == cell


def test_dangerous_cells_get_a_mark_and_safe_ones_do_not():
    assert sheet._safe("+94 77") == "'+94 77"
    assert sheet._safe("=SUM(A1)") == "'=SUM(A1)"
    assert sheet._safe("'=x") == "''=x" and sheet._safe("''=x") == "'''=x"
    assert sheet._safe("hello") == "hello" and sheet._safe("") == ""
    assert sheet._unsafe("'hello") == "'hello"  # only a guard mark is taken off


@pytest.mark.parametrize(
    "parts",
    [
        ["a", "b", "c"],
        ["a|b", "c\\d", "", "x\\|y"],
        ["", "", ""],
        ["ends with backslash\\", "next"],
        ["සල්ලි | කොහොමද", "si"],
    ],
)
def test_pipe_separated_lines_round_trip(parts):
    assert sheet._split(sheet._join(parts)) == parts


def test_split_reads_a_hand_typed_line_with_spaces():
    typed = sheet._split("  BTN_A |  TARGET |  ඔව් | Ow | Yes ")
    assert typed == ["BTN_A", "TARGET", "ඔව්", "Ow", "Yes"]
    assert sheet._split("a\\x|b") == ["a\\x", "b"]  # a backslash before another letter stays


# --- Reading the file ------------------------------------------------------------------------


def test_decode_takes_utf8_with_or_without_a_bom_and_utf16():
    assert sheet.decode("key\nසල්ලි".encode("utf-8-sig")) == "key\nසල්ලි"
    assert sheet.decode("key\nසල්ලි".encode()) == "key\nසල්ලි"
    assert sheet.decode(codecs.BOM_UTF16_LE + "key\tname".encode("utf-16-le")) == "key\tname"
    assert sheet.decode("key\tname".encode("utf-16")) == "key\tname"  # writes its own BOM


def test_decode_refuses_other_encodings_and_big_files():
    assert "UTF-8" in problems_of(lambda: sheet.decode(b"caf\xe9 \xff"))[0]
    assert "UTF-8" in problems_of(lambda: sheet.decode(codecs.BOM_UTF16_LE + b"a"))[0]
    assert "over 500 KB" in problems_of(lambda: sheet.decode(b"k" * (sheet.MAX_BYTES + 1)))[0]


def test_read_finds_the_delimiter_and_skips_blank_rows():
    for delimiter in (",", ";", "\t"):
        header = f"\ufeffKey{delimiter}Name{delimiter}\r\n"
        text = header + f"A_ONE{delimiter}One{delimiter}\r\n{delimiter * 2}\r\n\r\n"
        present, rows = sheet._read(text)
        assert present == {"key", "name"}
        assert rows == [(2, {"key": "A_ONE", "name": "One", "": ""})]


def test_read_keeps_line_breaks_inside_a_cell_and_numbers_rows_by_record():
    text = 'key,description\r\nA_ONE,"line one\r\nline two"\r\nA_TWO,"x"\r\n'
    assert sheet._read(text)[1] == [
        (2, {"key": "A_ONE", "description": "line one\nline two"}),
        (3, {"key": "A_TWO", "description": "x"}),
    ]


def test_read_takes_the_formula_guard_off_and_names_are_forgiving():
    present, rows = sheet._read("Key,SI-Latn Text\n'+94 77 123,'plain\n")
    assert present == {"key", "si_latn_text"}
    assert rows[0][1] == {"key": "+94 77 123", "si_latn_text": "'plain"}


def test_read_header_problems():
    assert "including" in problems_of(lambda: sheet._read(""))[0]
    assert "including" in problems_of(lambda: sheet._read("name,description\nx,y\n"))[0]
    assert problems_of(lambda: sheet._read("key,Name,name\nA,b,c\n")) == [
        'column "name" appears twice'
    ]
    unknown = problems_of(lambda: sheet._read("key,descripton,extra\nA,b,c\n"))
    assert len(unknown) == 1 and unknown[0].startswith("unknown columns: descripton, extra.")


def test_read_row_problems():
    assert "more cells" in problems_of(lambda: sheet._read("key\nA,stray\n"))[0]
    assert sheet._read("key\nA,\n")[1] == [(2, {"key": "A"})]  # an empty extra cell is fine
    assert "no name" in problems_of(lambda: sheet._read("key,,name\nA,oops,x\n"))[0]
    too_big = 'key,description\nA,"' + "x" * 200_000 + '"\n'
    assert "cannot read" in problems_of(lambda: sheet._read(too_big))[0]


# --- A row becomes a message -----------------------------------------------------------------

CURRENT = {
    "name": "Bonus",
    "model_available": True,
    "description": "Answers a customer who asks about the first deposit bonus.",
    "link_message": False,
    "variants": {
        "si": {"text": "හායි {first_name}", "text_no_name": "හායි"},
        "en": {"text": "Hello"},
    },
    "buttons": [{"button_id": "B1", "labels": {"si": "ඔව්", "en": "Yes"}, "target_key": "T_X"}],
    "triggers": [{"phrase": "bonus", "language": None, "after_key": None, "window_min": None}],
}


def build(cells, present, current=CURRENT):
    return sheet._item(cells["key"], cells, set(present), current)


def test_a_column_that_is_not_in_the_file_keeps_its_value():
    item, problems = build(blank(key="T_A", en_text="Hi"), {"key", "en_text"})
    assert problems == []
    assert item["variants"]["en"] == {"text": "Hi"}
    assert item["variants"]["si"] == CURRENT["variants"]["si"]
    assert item["buttons"] == CURRENT["buttons"] and item["triggers"] == CURRENT["triggers"]
    assert item["model_available"] is True and item["description"] == CURRENT["description"]
    assert "name" not in item  # the file has no name, or a blank one


def test_a_blank_cell_in_a_column_that_is_in_the_file_clears_it():
    present = {
        "key", "model_may_choose", "description", "si_text_no_name", "en_text",
        "buttons", "triggers",
    }  # fmt: skip
    item, problems = build(blank(key="T_A", model_may_choose="no"), present)
    assert problems == []
    assert item["model_available"] is False and item["description"] == ""
    assert item["variants"] == {"si": {"text": "හායි {first_name}"}}  # no-name gone, en removed
    assert item["buttons"] == [] and item["triggers"] == []


def test_flags_and_names():
    item, problems = build(
        blank(key="T_A", name="  A name ", model_may_choose=" YES ", link_message="Off"),
        {"key", "name", "model_may_choose", "link_message"},
    )
    assert problems == [] and item["name"] == "A name"
    assert item["model_available"] is True and item["link_message"] is False
    _, problems = build(blank(key="T_A", link_message="maybe"), {"key", "link_message"})
    assert problems == ["link_message: write yes or no"]


def test_a_language_with_only_a_no_name_text_keeps_it_for_the_validator_to_refuse():
    cells = blank(key="T_A", en_text="", en_text_no_name="Hi")
    item, _ = build(cells, {"key", "en_text", "en_text_no_name"})
    assert item["variants"]["en"] == {"text": "", "text_no_name": "Hi"}


def test_clearing_only_the_no_name_text_keeps_the_language():
    item, problems = build(blank(key="T_A"), {"key", "si_text_no_name"})
    assert problems == [] and item["variants"]["si"] == {"text": "හායි {first_name}"}
    bare, _ = build(blank(key="T_N", name="N"), {"key", "name", "en_text_no_name"}, None)
    assert "variants" not in bare  # nothing to remove, nothing to add


def test_a_new_message_without_text_is_a_draft_and_with_text_has_variants():
    draft, problems = build(blank(key="T_N", name="New"), {"key", "name", "si_text"}, None)
    assert problems == [] and "variants" not in draft
    full, _ = build(blank(key="T_N", si_text="හායි"), {"key", "si_text"}, None)
    assert full["variants"] == {"si": {"text": "හායි"}}
    assert full["model_available"] is False and full["buttons"] == []


def test_a_message_that_has_a_version_always_carries_its_variants():
    item, _ = build(blank(key="T_A"), {"key"})
    assert item["variants"] == CURRENT["variants"]
    emptied, _ = build(blank(key="T_A"), {"key", "si_text", "en_text"})
    assert (
        emptied["variants"] == {}
    )  # clearing the text removes the language; the validator refuses
    # a message left with no text at all


def test_buttons_and_triggers_are_read_line_by_line():
    cells = blank(
        key="T_A",
        buttons="B1 | T_X | ඔව් | Ow | Yes\n\n  B2|T_Y|||Go  \n",
        triggers="link eka | si-Latn | OFFER | 30\nhari | | |\nnow | en | OFFER | soon",
    )
    item, problems = build(cells, {"key", "buttons", "triggers"})
    assert problems == []
    assert item["buttons"] == [
        {
            "button_id": "B1",
            "target_key": "T_X",
            "labels": {"si": "ඔව්", "si-Latn": "Ow", "en": "Yes"},
        },
        {"button_id": "B2", "target_key": "T_Y", "labels": {"en": "Go"}},
    ]
    assert item["triggers"] == [
        {"phrase": "link eka", "language": "si-Latn", "after_key": "OFFER", "window_min": 30},
        {"phrase": "hari", "language": None, "after_key": None, "window_min": None},
        {"phrase": "now", "language": "en", "after_key": "OFFER", "window_min": "soon"},
    ]


def test_badly_shaped_lines_are_named():
    cells = blank(key="T_A", buttons="B1 | T_X | only three", triggers="fine | | | \nnot | enough")
    _, problems = build(cells, {"key", "buttons", "triggers"})
    assert problems == [
        f"buttons line 1: use {sheet.button_format(sheet.BUILTIN_LANGUAGES)}",
        f"triggers line 2: use {sheet.TRIGGER_FORMAT}",
    ]


def test_buttons_and_triggers_need_text_first():
    cells = blank(key="T_N", name="N", buttons="B1 | T_X | a | b | c")
    _, problems = build(cells, {"key", "name", "buttons"}, None)
    assert problems == [
        "write the text, in at least one language, before adding buttons or triggers"
    ]


# --- What changed ----------------------------------------------------------------------------


def test_diff_names_each_difference_in_plain_words():
    new = {
        **CURRENT,
        "model_available": False,
        "description": "x",
        "link_message": True,
        "variants": {"si": {"text": "හායි {first_name}"}, "en": {"text": "Hello there"}},
        "buttons": [],
        "triggers": [],
    }
    assert sheet._diff(CURRENT, new) == [
        "model may choose", "description", "link message",
        "si text without name", "en text", "buttons", "triggers",
    ]  # fmt: skip
    assert sheet._diff(CURRENT, CURRENT) == []
    assert sheet._diff(CURRENT, {**CURRENT, "name": "Bonus offer"}) == ["name"]
    only_si_latn = {**CURRENT, "variants": {**CURRENT["variants"], "si-Latn": {"text": "Hi"}}}
    assert sheet._diff(CURRENT, only_si_latn) == ["si-Latn text"]


# --- Smaller things the review found ---------------------------------------------------------


def test_minutes_stay_text_when_they_are_not_a_sensible_number():
    assert sheet._minutes("30") == 30 and sheet._minutes("") is None
    assert sheet._minutes("soon") == "soon"
    assert sheet._minutes("9" * 30) == "9" * 30  # int() is never asked; the validator names it
    assert sheet._minutes("9" * 5000) == "9" * 5000


def test_a_row_is_found_by_its_key_even_when_the_key_is_odd():
    row_of = {"T_A": 2, "bad: key": 3}
    assert sheet._with_row("T_A: name: 1-100 characters", row_of) == (
        "row 2 (T_A): name: 1-100 characters"
    )
    assert sheet._with_row("bad: key: key: 2-50 capital letters", row_of) == (
        "row 3 (bad: key): key: 2-50 capital letters"
    )
    assert sheet._with_row("something else", row_of) == "something else"


def test_a_file_with_old_mac_line_endings_and_semicolons_is_read():
    text = "key;en_text;description\rA_ONE;Hello, there;one, two\rA_TWO;Hi;x\r"
    present, rows = sheet._read(text)
    assert present == {"key", "en_text", "description"}
    assert rows[0] == (2, {"key": "A_ONE", "en_text": "Hello, there", "description": "one, two"})
    assert rows[1][0] == 3


def test_the_guard_mark_comes_off_a_cell_that_starts_with_a_line_break():
    exported = sheet._safe("\rtext")
    assert exported == "'\rtext"
    assert sheet._read(f'key,description\nA,"{exported}"\n')[1][0][1]["description"] == "\ntext"
