"""Tests for flatform extractor internals (extractors/flatform/)."""

from __future__ import annotations

import pathlib
import tempfile
from typing import Any, cast

import pytest

from documentai_api.mappings.forms.registry import apply_revision
from documentai_api.mappings.forms.types import (
    FormDefinition,
    RevisionDefinition,
)
from documentai_api.utils.geometry import BoundingBox
from documentai_api.utils.radio_detection import circle_density
from documentai_api.utils.textract_response_parser import Entry, TextractResponseParser


def _load_spec(yaml_body: str) -> RevisionDefinition:
    from documentai_api.mappings.forms.spec_loader import load_revision
    from documentai_api.mappings.forms.spec_parser import load_spec_parser

    text = 'meta:\n  form_slug: "x"\n  revision: "1"\n' + yaml_body
    load_spec_parser(text, "test/spec.yaml")
    with tempfile.TemporaryDirectory() as d:
        spec = pathlib.Path(d) / "spec.yaml"
        spec.write_text(text)
        return load_revision(spec)[1]


def _named_rows_form() -> tuple[FormDefinition, RevisionDefinition]:
    rev = _load_spec(
        "sections:\n  sec:\n    page: 1\n    fields:\n"
        "      costs:\n"
        '        each: {rent: "Rent", tel: "Telephone"}\n'
        "        fields:\n"
        '          paid: {label: "Paid", description: "Description for Paid", type: checkbox, page: 1}\n'
        '          amount: {label: "Amount", description: "Description for Amount", page: 1, format: money}\n'
        '          who: {label: "Who Pays?", description: "Description for Who Pays?", page: 1}\n',
    )
    return apply_revision(FormDefinition(form_id="x"), rev), rev


def test_circle_density_ignores_text_beside_the_option():
    """Letters next to the option are not mistaken for its circle."""
    from PIL import Image, ImageDraw

    img = Image.new("L", (1000, 1000), 255)
    draw = ImageDraw.Draw(img)
    for i in range(4):
        draw.rectangle([300 + i * 14, 500, 308 + i * 14, 530], fill=0)
    word = BoundingBox(Left=0.4, Top=0.5, Width=0.05, Height=0.03)

    assert circle_density(img, word, "before") is None


@pytest.mark.parametrize(
    ("placement", "expected_top"),
    [("after", 0.30), ("below", 0.33), ("above", 0.27)],
)
def test_option_text_is_found_where_the_placement_says(placement, expected_top):
    """The same word appears on the question's row, above it and below it; placement picks one."""
    anchor = Entry("Question?", page=1, left=0.20, top=0.30, width=0.1, height=0.01)
    candidates = [
        Entry("Yes", page=1, left=0.33, top=0.30, height=0.01),  # after
        Entry("Yes", page=1, left=0.21, top=0.33, height=0.01),  # below
        Entry("Yes", page=1, left=0.21, top=0.27, height=0.01),  # above
    ]

    result = TextractResponseParser.nearest(candidates, anchor, placement)
    assert result is not None
    assert result.top == expected_top


def test_named_rows_read_each_row_by_label_in_side_by_side_blocks():
    from types import SimpleNamespace

    from documentai_api.extractors.flatform.collector import Collector
    from documentai_api.extractors.flatform.tables import match_named_rows
    from documentai_api.utils.textract_response_parser import TableData

    form, _ = _named_rows_form()
    table = TableData(
        1,
        [
            ["", "Expenses", "Amount", "Who Pays?", "", "Expenses", "Amount", "Who Pays?"],
            ["SELECTED,", "Rent", "$ 716", "Maria", "NOT_SELECTED,", "Telephone", "$ 100", ""],
        ],
    )
    collector = Collector(form)
    match_named_rows(
        form, cast(TextractResponseParser, SimpleNamespace(table_list=[table])), collector
    )
    rows = collector.raw["sec"]
    assert rows[(("rent", 0),)] == {"paid": "true", "amount": "716", "who": "Maria"}
    assert rows[(("tel", 0),)] == {"paid": "false", "amount": "100"}


def test_nested_repeat_rows_are_read_from_one_table_per_parent_in_side_by_side_blocks():
    from types import SimpleNamespace

    from documentai_api.extractors.flatform.collector import Collector
    from documentai_api.extractors.flatform.tables import match_nested_table_groups
    from documentai_api.utils.textract_response_parser import TableData

    rev = _load_spec(
        "sections:\n  sec:\n    page: 1\n    fields:\n"
        "      pol:\n        repeat: 2\n        fields:\n"
        '          holder: {label: "Holder", description: "Description for Holder", page: 1}\n'
        "          kid:\n            repeat: 4\n            fields:\n"
        '              name: {label: "Member", description: "Description for Member", page: 1}\n'
        '              rel: {label: "Relationship", description: "Description for Relationship", page: 1}\n',
    )
    form = apply_revision(FormDefinition(form_id="x"), rev)
    header = ["Member", "Relationship", "Member", "Relationship"]
    first = TableData(1, [header, ["Ann", "Self", "Cy", "Aunt"], ["Bo", "Son", "", ""]])
    second = TableData(1, [header, ["Di", "Self", "", ""], ["", "", "", ""]])
    other = TableData(1, [["Unrelated", "Table"], ["x", "y"]])
    collector = Collector(form)
    match_nested_table_groups(
        form,
        cast(TextractResponseParser, SimpleNamespace(table_list=[first, other, second])),
        collector,
    )
    kids = {levels: fields for levels, fields in collector.raw["sec"].items()}
    assert kids[(("pol", 0), ("kid", 0))] == {"name": "Ann", "rel": "Self"}
    assert kids[(("pol", 0), ("kid", 1))] == {"name": "Bo", "rel": "Son"}
    assert kids[(("pol", 0), ("kid", 2))] == {"name": "Cy", "rel": "Aunt"}
    assert kids[(("pol", 1), ("kid", 0))] == {"name": "Di", "rel": "Self"}
    assert (("pol", 1), ("kid", 1)) not in kids


def test_a_header_that_is_part_of_the_label_matches_only_when_partial_is_allowed():
    from documentai_api.extractors.flatform.tables import find_header_columns

    headers = ["", "Name & Address:", "Telephone"]
    label = "Name, Address & Telephone"
    assert find_header_columns(label, headers, partial=True) == [1]
    assert find_header_columns(label, headers, partial=False) == []
    assert find_header_columns("Telephone", headers, partial=False) == [2]


def test_a_wrapped_label_anchors_through_the_word_run_when_no_line_matches():
    from types import SimpleNamespace

    from documentai_api.extractors.flatform.labels import Target, anchor_on_line
    from documentai_api.utils.textract_response_parser import KeyValues, TextractResponseParser

    rev = _load_spec(
        "sections:\n  sec:\n    page: 1\n    fields:\n"
        '      who: {label: "Name of person requesting an accommodation:", description: "Description for Name of person requesting an accommodation:", value_placement: after, page: 1}\n',
    )
    form = apply_revision(FormDefinition(form_id="x"), rev)

    def word(text: str, left: float, top: float, n: int) -> dict[str, Any]:
        box = {"Left": left, "Top": top, "Width": 0.05, "Height": 0.01}
        return {
            "Id": f"w{n}",
            "BlockType": "WORD",
            "Text": text,
            "Page": 1,
            "Geometry": {"BoundingBox": box},
        }

    words = [("Name", 0.6), ("of", 0.66), ("person", 0.72), ("requesting", 0.78), ("an", 0.84)]
    blocks = [word(t, left, 0.087, i) for i, (t, left) in enumerate(words)]
    blocks.append(word("accommodation:", 0.6, 0.105, 9))
    doc = TextractResponseParser(blocks)
    doc_like = SimpleNamespace(lines=KeyValues(), find_phrase=doc.find_phrase)
    target = Target((), "sec.who", False)
    anchor, value = anchor_on_line(
        form,
        cast(TextractResponseParser, doc_like),
        target,
        "Name of person requesting an accommodation:",
        1,
        0,
    )
    assert anchor is not None
    assert anchor.value == "accommodation:"
    assert value == ""


def _word_blocks(
    words: list[tuple[str, float, float]], handwritten: bool = False
) -> list[dict[str, Any]]:
    return [
        {
            "Id": f"w{i}",
            "BlockType": "WORD",
            "Text": text,
            "Page": 1,
            "TextType": "HANDWRITING" if handwritten and text[0].isalnum() else "PRINTED",
            "Geometry": {"BoundingBox": {"Left": left, "Top": top, "Width": 0.05, "Height": 0.01}},
        }
        for i, (text, left, top) in enumerate(words)
    ]


def _line_blocks(lines: list[tuple[str, float, float, float, float]]) -> list[dict[str, Any]]:
    """Minimal LINE blocks accepted by trp: (text, left, top, width, height)."""
    return [
        {
            "Id": f"l{i}",
            "BlockType": "LINE",
            "Text": text,
            "Confidence": 99.0,
            "Page": 1,
            "Geometry": {
                "BoundingBox": {"Left": left, "Top": top, "Width": width, "Height": height},
                "Polygon": [],
            },
        }
        for i, (text, left, top, width, height) in enumerate(lines)
    ]


def test_text_fragment_after_ends_a_text_value_at_the_printed_text_after_it():
    from documentai_api.extractors.flatform.collector import Collector
    from documentai_api.extractors.flatform.labels import match_nearby
    from documentai_api.utils.form_output import parse_path

    rev = _load_spec(
        "sections:\n  sec:\n    page: 1\n    fields:\n"
        '      who: {label: "Name:", description: "Description for Name:", value_placement: after, text_fragment_after: "Phone:", page: 1}\n',
    )
    form = apply_revision(FormDefinition(form_id="x"), rev)
    doc = TextractResponseParser(
        _word_blocks(
            [
                ("Name:", 0.05, 0.20),
                ("Ann", 0.12, 0.20),
                ("Lee", 0.18, 0.20),
                ("Phone:", 0.40, 0.20),
                ("555-0100", 0.50, 0.20),
            ]
        )
    )
    anchor = Entry("Name:", 1, 0.05, 0.20, 0.05, 0.01)
    collector = Collector(form)

    match_nearby(form, doc, {"sec.who": anchor}, collector)

    p = parse_path("sec.who")
    assert p is not None
    assert collector.raw["sec"][p.levels]["who"] == "Ann Lee"


def test_before_value_placement_reads_the_value_printed_before_its_caption():
    """Each value is the nearest one before its caption, as in 5 (hours per day) 4 (days per week)."""
    from documentai_api.extractors.flatform.collector import Collector
    from documentai_api.extractors.flatform.labels import match_nearby
    from documentai_api.utils.form_output import parse_path

    rev = _load_spec(
        "sections:\n  sec:\n    page: 1\n    fields:\n"
        '      hours: {label: "(hours per day)", description: "Description for (hours per day)", value_placement: before, page: 1}\n'
        '      days: {label: "(days per week)", description: "Description for (days per week)", value_placement: before, page: 1}\n'
        '      start: {label: "Start", description: "Description for Start", value_placement: before, format: date, page: 1}\n',
    )
    form = apply_revision(FormDefinition(form_id="x"), rev)
    doc = TextractResponseParser(
        _line_blocks(
            [
                ("5", 0.06, 0.20, 0.02, 0.01),
                ("(hours per day)", 0.15, 0.20, 0.10, 0.01),
                ("4", 0.30, 0.20, 0.02, 0.01),
                ("(days per week)", 0.35, 0.20, 0.10, 0.01),
            ]
        )
        + _word_blocks([("01/02/2026", 0.60, 0.30), ("Start", 0.70, 0.30)])
    )
    anchors = {
        "sec.hours": Entry("(hours per day)", 1, 0.15, 0.20, 0.10, 0.01),
        "sec.days": Entry("(days per week)", 1, 0.35, 0.20, 0.10, 0.01),
        "sec.start": Entry("Start", 1, 0.70, 0.30, 0.05, 0.01),
    }
    collector = Collector(form)

    match_nearby(form, doc, anchors, collector)

    got = {}
    for name in ("hours", "days", "start"):
        p = parse_path(f"sec.{name}")
        assert p is not None
        got[name] = collector.raw["sec"][p.levels][name]
    assert got == {"hours": "5", "days": "4", "start": "2026-01-02"}


def test_before_is_an_accepted_value_placement():
    rev = _load_spec(
        "sections:\n  sec:\n    page: 1\n    fields:\n"
        '      who: {label: "Hours", description: "Description for Hours", value_placement: before, page: 1}\n',
    )
    assert rev.value_placements["sec.who"] == "before"


def test_text_fragment_after_requires_an_after_value_placement():
    with pytest.raises(ValueError, match="text_fragment_after needs value_placement: after"):
        _load_spec(
            "sections:\n  sec:\n    page: 1\n    fields:\n"
            '      who: {label: "Name:", description: "Description for Name:", text_fragment_after: "Phone:", page: 1}\n',
        )


def test_text_fragment_above_anchors_a_below_field_on_the_matching_line():
    """text_fragment_above finds the LINE containing the fragment and returns its left edge as anchor."""
    from documentai_api.extractors.flatform.labels import Target, anchor_on_line

    rev = _load_spec(
        "sections:\n  sec:\n    page: 1\n    fields:\n"
        "      dates:\n"
        '        label: "seen on the following date(s)"\n'
        '        description: "Description for seen on the following date(s)"\n'
        "        value_placement: below\n"
        '        text_fragment_above: "seen on the following date(s)"\n'
        "        page: 1\n",
    )
    form = apply_revision(FormDefinition(form_id="x"), rev)
    doc = TextractResponseParser(
        _line_blocks(
            [
                ("The patient will be seen on the following date(s):", 0.05, 0.30, 0.80, 0.01),
                ("03/12/2026", 0.09, 0.34, 0.10, 0.01),
            ]
        )
    )
    target = Target((), "sec.dates", False)
    # occurrence_i=1 simulates the second occurrence not being found by KV pass
    anchor, value = anchor_on_line(form, doc, target, "seen on the following date(s)", 1, 1)
    assert anchor is not None
    # line_start returns the leftmost word of the matching LINE
    assert anchor.left == pytest.approx(0.05, abs=0.01)
    assert value == ""


def test_text_fragment_above_requires_a_below_value_placement():
    with pytest.raises(ValueError, match="text_fragment_above needs value_placement: below"):
        _load_spec(
            "sections:\n  sec:\n    page: 1\n    fields:\n"
            '      who: {label: "Name:", description: "Description for Name:", text_fragment_above: "Name:", page: 1}\n',
        )


def test_text_fragment_below_stops_line_search_before_the_stop_line():
    """text_fragment_below excludes LINEs at or below the stop line so the wrong value is not picked up."""
    from documentai_api.extractors.flatform.collector import Collector
    from documentai_api.extractors.flatform.labels import match_nearby
    from documentai_api.utils.form_output import parse_path

    rev = _load_spec(
        "sections:\n  sec:\n    page: 1\n    fields:\n"
        "      dates:\n"
        '        label: "seen on the following date(s)"\n'
        '        description: "Description for seen on the following date(s)"\n'
        "        value_placement: below\n"
        '        text_fragment_above: "seen on the following date(s)"\n'
        '        text_fragment_below: "Next section"\n'
        "        page: 1\n",
    )
    form = apply_revision(FormDefinition(form_id="x"), rev)
    doc = TextractResponseParser(
        _line_blocks(
            [
                ("The patient will be seen on the following date(s):", 0.05, 0.30, 0.80, 0.01),
                ("03/12/2026", 0.09, 0.34, 0.10, 0.01),
                ("Next section header", 0.05, 0.40, 0.50, 0.01),
                ("03/15/2026", 0.09, 0.45, 0.10, 0.01),
            ]
        )
    )
    anchor = Entry("date(s):", 1, left=0.05, top=0.30, width=0.10, height=0.01)
    collector = Collector(form)
    match_nearby(form, doc, {"sec.dates": anchor}, collector)
    p = parse_path("sec.dates")
    assert p is not None
    # 03/15/2026 is below the stop line and must not be picked
    assert collector.raw["sec"][p.levels]["dates"] == "03/12/2026"


def test_text_fragment_below_requires_a_below_value_placement():
    with pytest.raises(ValueError, match="text_fragment_below needs value_placement: below"):
        _load_spec(
            "sections:\n  sec:\n    page: 1\n    fields:\n"
            '      who: {label: "Name:", description: "Description for Name:", text_fragment_below: "Next:", page: 1}\n',
        )
