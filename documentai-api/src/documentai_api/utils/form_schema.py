"""Describe a form revision's extraction response: a sample with placeholders, or a schema.

Both walk the revision's expanded fields through the same path parsing and collapse step the
extractors use, so repeats are lists, groups nest and yes/no pairs are `{yes_checkbox, no_checkbox}`.
"""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, Any

from documentai_api.utils.form_output import collapse_raw, parse_path, raw_store

if TYPE_CHECKING:
    from documentai_api.forms.spec.types import RevisionDefinition, SpecField

# Appended to a field's instruction so the model returns what the normalizers emit.
_FORMAT_HINTS = {
    "date": "YYYY-MM-DD format.",
    "phone": "Digits only, no spaces or punctuation.",
    "sex": "M or F.",
}


class Values(StrEnum):
    EMPTY = "empty"
    LABEL = "label"
    PATH = "path"


def _placeholder(mapping: SpecField, values: Values) -> str:
    if values is Values.EMPTY:
        return ""
    if values is Values.PATH:
        return mapping.path
    if mapping.type == "checkbox":
        return "checked"
    if mapping.type == "radio" and mapping.options:
        return mapping.options[0].value
    return mapping.label or mapping.path


def _collapse(
    mappings: list[SpecField], rev: RevisionDefinition, values: Values
) -> tuple[dict[str, Any], dict[str, str], list[str]]:
    raw: dict[str, Any] = {}
    invalid: set[Any] = set()
    skipped: list[str] = []
    for mapping in mappings:
        parsed = parse_path(mapping.path)
        if parsed is None:
            skipped.append(mapping.path)
            continue
        raw_store(raw, invalid, parsed, _placeholder(mapping, values), True)
    sections, flat = collapse_raw(raw, {}, rev.repeating_tables)
    return sections, flat, skipped


def sample_response(
    rev: RevisionDefinition, values: Values = Values.EMPTY
) -> tuple[dict[str, Any], dict[str, str], list[str]]:
    """Return (sections, flat keys, unparseable paths) for a revision filled with placeholders."""
    return _collapse(rev.fields, rev, values)


def _drop_empty_rows(node: Any) -> Any:
    """Remove the `{}` rows that padding leaves in a list when a page holds only later rows."""
    if isinstance(node, dict):
        return {k: _drop_empty_rows(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_drop_empty_rows(v) for v in node if v != {}]
    return node


def sample_response_by_page(
    rev: RevisionDefinition, values: Values = Values.EMPTY
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, str]], list[str]]:
    """Return ({page: sections}, {page: flat keys}, unparseable paths).

    Each page holds only the fields printed on it, with sections, groups and rows nested as in the
    full response. A table that runs over several pages shows just its rows for that page, so row
    positions within a page are not the row indexes of the whole table. Pages are keyed "01", "02"
    so they sort in page order, and fields with no page go under "unknown".
    """
    by_page: dict[str, list[SpecField]] = {}
    for mapping in rev.fields:
        by_page.setdefault(
            f"{mapping.page:02d}" if mapping.page is not None else "unknown", []
        ).append(mapping)

    def order(page: str) -> tuple[int, int]:
        return (1, 0) if page == "unknown" else (0, int(page))

    pages: dict[str, dict[str, Any]] = {}
    flats: dict[str, dict[str, str]] = {}
    skipped: list[str] = []
    for page in sorted(by_page, key=order):
        sections, flat, bad = _collapse(by_page[page], rev, values)
        pages[page] = _drop_empty_rows(sections)
        flats[page] = flat
        skipped += bad
    return pages, flats, skipped


def _choice_hint(mapping: SpecField) -> str | None:
    """Tell the model the tokens a checkbox or radio field holds, as the extractors emit them."""
    if mapping.type == "checkbox":
        return '"true" if the box is checked, "false" if not.'
    if mapping.type == "radio" and mapping.options:
        choices = ", ".join(f'"{o.value}" ({o.label})' for o in mapping.options)
        return f"The marked option, one of: {choices}. Empty if none is marked."
    return None


def _leaf(mapping: SpecField) -> dict[str, Any]:
    instruction = mapping.label or mapping.path.rsplit(".", 1)[-1]
    hints = [h for h in (_FORMAT_HINTS.get(mapping.format or ""), _choice_hint(mapping)) if h]
    if hints and not instruction.endswith((".", "?", ":")):
        instruction += "."
    return {
        "type": "string",
        "inferenceType": "explicit",
        "instruction": " ".join([instruction, *hints]),
    }


def build_schema(
    form_id: str, description: str, rev: RevisionDefinition
) -> tuple[dict[str, Any], list[str]]:
    """Return (blueprint-style JSON schema of the response, unparseable paths).

    Sections and groups are `object`s, repeating tables are `array`s of row objects, every field
    is a string, and a yes/no group's `instruction` is its question.
    """
    root: dict[str, Any] = {"type": "object", "properties": {}}
    skipped: list[str] = []

    for mapping in rev.fields:
        parsed = parse_path(mapping.path)
        if parsed is None:
            skipped.append(mapping.path)
            continue

        node = root["properties"].setdefault(parsed.section, {"type": "object", "properties": {}})
        for depth, (name, _) in enumerate(parsed.levels):
            chain = ".".join(parsed.chain[: depth + 1])
            repeating = f"{parsed.section}.{chain}" in rev.repeating_tables
            child = node["properties"].setdefault(
                name,
                {"type": "array", "items": {"type": "object", "properties": {}}}
                if repeating
                else {"type": "object", "properties": {}},
            )
            if mapping.group_label and depth == len(parsed.levels) - 1:
                child.setdefault("instruction", mapping.group_label)
            node = child["items"] if repeating else child
        node["properties"].setdefault(parsed.field, _leaf(mapping))

    return (
        {
            "description": description,
            "$schema": "http://json-schema.org/draft-07/schema#",
            "type": "object",
            "class": form_id,
            "definitions": {},
            "properties": root["properties"],
        },
        skipped,
    )
