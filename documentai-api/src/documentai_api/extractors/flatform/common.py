"""Helpers shared by the flat form extraction passes."""

from __future__ import annotations

from documentai_api.mappings.forms.types import FormDefinition
from documentai_api.utils.form_output import parse_path
from documentai_api.utils.normalizers import normalize_value
from documentai_api.utils.textract_response_parser import (
    SELECTION_VALUES,
    Entry,
    TextractResponseParser,
)


def normalize_field_value(form: FormDefinition, schema_path: str, value: str) -> tuple[str, bool]:
    """Apply acroform_values mapping, checkbox normalisation, then format validation."""
    value_map = form.acroform_values.get(schema_path)
    if value_map and value in value_map:
        value = value_map[value]

    if form.types.get(schema_path) == "checkbox":
        value = SELECTION_VALUES.get(value, value)

    return normalize_value(form.formats.get(schema_path), value)


def row_sort_key(form: FormDefinition, schema_path: str) -> tuple[int, ...]:
    """Sort key putting a path's rows in the order they are read on the page.

    Rows of a repeat laid out side by side ("across") are read before the rows nested inside
    them, so their index sorts last.
    """
    parsed = parse_path(schema_path)
    if parsed is None:
        return ()
    down: list[int] = []
    across: list[int] = []
    for depth, (_, idx) in enumerate(parsed.levels):
        table = f"{parsed.section}.{'.'.join(parsed.chain[: depth + 1])}"
        (across if table in form.across_tables else down).append(idx)
    return (*down, *across)


def label_lines(doc: TextractResponseParser, label: str, page: int | None) -> list[Entry]:
    """The LINE entries printing `label` on `page` (any page if None), in reading order.

    A label that wraps across lines, or shares one with other text, is found as a phrase instead.
    """
    # a line that only contains the label is not the label: its end is where the label ends
    lines = [
        e for e in doc.lines.occurrences(label, contained=False) if page is None or e.page == page
    ]
    if not lines:
        lines = doc.find_phrase(label, page)
    return lines
