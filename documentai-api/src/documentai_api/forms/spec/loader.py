"""Spec YAML loading and field registration for standard form definitions.

Parses a spec.yaml file into a RevisionDefinition by delegating shorthand
expansion to spec_expander and then wiring up all field mappings.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from documentai_api.constants.forms import (
    YES_CHECKBOX,
)
from documentai_api.forms.spec.expander import expand_spec
from documentai_api.forms.spec.footer import build_footer_pattern
from documentai_api.forms.spec.parser import load_spec_parser
from documentai_api.forms.spec.types import (
    CIRCLE_POSITIONS,
    OPTIONS_PLACEMENTS,
    VALUE_PLACEMENTS,
    NamedRows,
    RadioField,
    RadioOption,
    RevisionDefinition,
    SpecField,
    SpecMetadata,
)
from documentai_api.forms.spec.validator import (
    validate_metadata,
    validate_row_keys,
)
from documentai_api.logging import get_logger
from documentai_api.utils.form_output import ParsedPath, parse_path

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Field registration
# ---------------------------------------------------------------------------


def _register_acroform(rev: RevisionDefinition, mapping: SpecField, schema_path: str) -> None:
    """Register acroform field keys and value maps on the revision."""
    if mapping.acroform:
        rev.acroform_fields[mapping.acroform] = schema_path
    if mapping.acroform_values:
        if not mapping.acroform:
            for pdf_key in mapping.acroform_values:
                rev.acroform_fields[pdf_key] = schema_path
        rev.acroform_values[schema_path] = mapping.acroform_values


def _register_options(
    spec_name: str, rev: RevisionDefinition, mapping: SpecField, schema_path: str
) -> None:
    """Register a RadioField on the revision if the mapping has options."""
    if not mapping.options:
        return
    if (
        mapping.options_placement not in OPTIONS_PLACEMENTS
        or mapping.circle_position not in CIRCLE_POSITIONS
    ):
        raise ValueError(
            f"{spec_name}: {schema_path}: options_placement must be one of {OPTIONS_PLACEMENTS} "
            f"and circle_position one of {CIRCLE_POSITIONS}"
        )
    rev.radios[schema_path] = RadioField(
        mapping.options, mapping.options_placement, mapping.circle_position
    )


def _register_named_row(
    rev: RevisionDefinition, mapping: SpecField, parsed: ParsedPath | None
) -> None:
    """Add this field to its NamedRows group when it carries a row_label from an _each expansion."""
    if not mapping.row_label:
        return
    if parsed is not None and len(parsed.levels) == 1:
        group = next((g for g in rev.named_rows if g.template == mapping.each_group), None)
        if group is None:
            group = NamedRows(mapping.each_group, parsed.section, mapping.page)
            rev.named_rows.append(group)
        group.rows[parsed.chain[0]] = mapping.row_label
        group.fields.setdefault(parsed.field, (mapping.label, mapping.type))


def _register_yes_no(
    rev: RevisionDefinition,
    mapping: SpecField,
    schema_path: str,
    declared_tables: set[str],
    parsed: ParsedPath | None,
) -> None:
    """Register a yes/no checkbox pair and, when inside a declared repeat table, its table_yes_no entry."""
    if mapping.type != "checkbox" or not mapping.group_label or not mapping.label:
        return
    rev.yes_no_fields[schema_path] = (mapping.group_label, mapping.label)
    if mapping.page is not None:
        rev.field_pages[schema_path] = mapping.page
    if (
        parsed is not None
        and len(parsed.levels) == 2
        and f"{parsed.section}.{parsed.chain[0]}" in declared_tables
        and parsed.field == YES_CHECKBOX
    ):
        table = f"{parsed.section}.{parsed.chain[0]}"
        rev.table_yes_no.setdefault((table, mapping.page), {}).setdefault(
            parsed.chain[1], (mapping.group_label, [])
        )[1].append(schema_path.rsplit(".", 1)[0])


def _register_kv_lookup(rev: RevisionDefinition, mapping: SpecField, schema_path: str) -> None:
    """Register the field for Textract KV extraction, using the label as the lookup key.

    Fires for plain text/checkbox fields that aren't yes/no pairs, grouped checkboxes or named
    rows, and for a radio group, whose label is the question text that locates its options.
    """
    is_radio = mapping.type == "radio" and bool(mapping.options)
    if (
        not mapping.label
        or (mapping.type not in ("text", "checkbox") and not is_radio)
        or mapping.group_label
        or (mapping.options and not is_radio)
        or mapping.label.strip().lower() in ("yes", "no")
        or mapping.row_label
    ):
        return
    if mapping.page is not None:
        rev.field_pages[schema_path] = mapping.page
    rev.textract_fields.setdefault(mapping.label, []).append(schema_path)


def _register_table_groups(
    spec_name: str,
    rev: RevisionDefinition,
    mapping: SpecField,
    schema_path: str,
    declared_tables: set[str],
    parsed: ParsedPath | None,
) -> None:
    """Register the field into table_groups or nested_table_groups.

    Only fires when all ancestor tables are declared repeats.
    """
    if parsed is None:
        logger.warning(
            f"{spec_name}: {schema_path}: not a valid schema path, extraction will drop its value"
        )
        return
    for depth, (_, idx) in enumerate(parsed.levels):
        if idx > 0:
            rev.repeating_tables.add(f"{parsed.section}.{'.'.join(parsed.chain[: depth + 1])}")
    if not parsed.levels:
        return
    tables = [
        f"{parsed.section}.{'.'.join(parsed.chain[: depth + 1])}"
        for depth in range(len(parsed.levels))
    ]
    if (
        all(t in declared_tables for t in tables)
        and mapping.type == "text"
        and mapping.label
        and not mapping.acroform
    ):
        groups = rev.table_groups if len(tables) == 1 else rev.nested_table_groups
        groups.setdefault((tables[-1], mapping.page), {}).setdefault(
            parsed.field, (mapping.label, [])
        )[1].append(schema_path)


def _build_field_mapping(
    schema_path: str, entry: dict[str, Any], defaults: dict[str, Any]
) -> SpecField:
    """Construct a SpecField from a raw spec entry, falling back to spec-level defaults."""
    return SpecField(
        path=schema_path,
        label=entry.get("label", ""),
        description=entry.get("description", ""),
        display_name=entry.get("display_name", ""),
        group_label=entry.get("group_label", ""),
        page=entry.get("page"),
        type=entry.get("type", "text"),
        format=entry.get("format"),
        acroform=entry.get("acroform"),
        options=[RadioOption(value=o["value"], label=o["label"]) for o in entry.get("options", [])],
        options_placement=entry.get("options_placement", defaults["options_placement"]),
        circle_position=entry.get("circle_position", defaults["circle_position"]),
        acroform_values=entry.get("acroform_values", {}),
        value_placement=entry.get("value_placement", defaults["value_placement"]),
        text_fragment_after=entry.get("text_fragment_after", ""),
        text_fragment_above=entry.get("text_fragment_above", ""),
        text_fragment_below=entry.get("text_fragment_below", ""),
        row_label=entry.get("row_label", ""),
        each_group=entry.get("each_group", ""),
    )


def _register_field_metadata(
    spec_name: str,
    rev: RevisionDefinition,
    mapping: SpecField,
    schema_path: str,
    declared_tables: set[str],
    parsed: ParsedPath | None,
) -> None:
    """Record format, type, value_placement, and all extraction registrations for one field."""
    if mapping.format:
        rev.formats[schema_path] = mapping.format

    if mapping.type != "text":
        rev.types[schema_path] = mapping.type

    if mapping.value_placement is not None:
        if mapping.value_placement not in VALUE_PLACEMENTS:
            raise ValueError(
                f"{spec_name}: {schema_path}: value_placement must be one of {VALUE_PLACEMENTS}"
            )
        rev.value_placements[schema_path] = mapping.value_placement

    if mapping.text_fragment_after:
        if mapping.value_placement != "after":
            raise ValueError(
                f"{spec_name}: {schema_path}: text_fragment_after needs value_placement: after"
            )
        rev.text_fragment_after[schema_path] = mapping.text_fragment_after

    if mapping.text_fragment_above:
        if mapping.value_placement != "below":
            raise ValueError(
                f"{spec_name}: {schema_path}: text_fragment_above needs value_placement: below"
            )
        rev.text_fragment_above[schema_path] = mapping.text_fragment_above

    if mapping.text_fragment_below:
        if mapping.value_placement != "below":
            raise ValueError(
                f"{spec_name}: {schema_path}: text_fragment_below needs value_placement: below"
            )
        rev.text_fragment_below[schema_path] = mapping.text_fragment_below

    _register_named_row(rev, mapping, parsed)
    _register_yes_no(rev, mapping, schema_path, declared_tables, parsed)
    _register_kv_lookup(rev, mapping, schema_path)
    _register_table_groups(spec_name, rev, mapping, schema_path, declared_tables, parsed)


# ---------------------------------------------------------------------------
# Revision loading
# ---------------------------------------------------------------------------


def _build_revision(spec_metadata: SpecMetadata) -> RevisionDefinition:
    """Construct a RevisionDefinition from validated spec metadata."""
    rev = RevisionDefinition(
        revision=spec_metadata.revision,
        document_type=spec_metadata.document_type,
        footer_pattern=build_footer_pattern(spec_metadata.footer) if spec_metadata.footer else None,
        footer_position=spec_metadata.footer_position,
        key_phrases=spec_metadata.key_phrases,
    )
    rev.circle_position = spec_metadata.circle_position
    rev.textract_features = spec_metadata.textract_features
    return rev


def load_revision(path: Path) -> tuple[SpecMetadata, RevisionDefinition]:
    """Parse a spec.yaml file into its meta table and a RevisionDefinition."""
    spec_name = f"{path.parent.name}/{path.name}"
    _, raw = load_spec_parser(path.read_text(encoding="utf-8"), spec_name)

    spec_metadata = validate_metadata(spec_name, raw.get("meta", {}))
    revision = _build_revision(spec_metadata)
    revision.section_display_names = dict(raw["meta"].get("_section_display_names", {}))
    defaults = {
        "options_placement": spec_metadata.options_placement,
        "circle_position": spec_metadata.circle_position,
        "value_placement": spec_metadata.value_placement,
    }

    repeats = expand_spec(spec_name, raw)
    fields = repeats.fields
    revision.across_tables = repeats.across_tables
    revision.row_keys = repeats.row_keys
    revision.repeating_tables.update(repeats.declared_tables)

    validate_row_keys(spec_name, fields, repeats.row_keys)

    for schema_path, entry in fields.items():
        if schema_path == "meta" or not isinstance(entry, dict):
            continue

        mapping = _build_field_mapping(schema_path, entry, defaults)
        if not mapping.description:
            raise ValueError(f"{spec_name}: {schema_path}: missing required 'description'")
        if not mapping.display_name:
            raise ValueError(f"{spec_name}: {schema_path}: missing required 'display_name'")
        revision.fields.append(mapping)
        _register_acroform(revision, mapping, schema_path)
        _register_options(spec_name, revision, mapping, schema_path)
        parsed = parse_path(schema_path)
        _register_field_metadata(
            spec_name, revision, mapping, schema_path, repeats.declared_tables, parsed
        )

    return spec_metadata, revision
