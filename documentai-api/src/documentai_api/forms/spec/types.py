"""Dataclasses and constants for standard form field mappings."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

OPTIONS_PLACEMENTS = ("after", "above", "below")
CIRCLE_POSITIONS = ("before", "after", "above", "below")
VALUE_PLACEMENTS = ("before", "after", "above", "below")
FOOTER_POSITIONS = ("top", "bottom")
TEXTRACT_FEATURES = ("FORMS", "LAYOUT", "TABLES")
_DEFAULT_TEXTRACT_FEATURES = ["FORMS", "TABLES"]


@dataclass
class KeyPhraseGroup:
    """A set of phrases that must all appear in the document, associated with a specific page."""

    page: int
    phrases: list[str]


@dataclass
class SpecMetadata:
    """Validated and typed fields extracted from a spec's [meta] table."""

    form_slug: str
    revision: str
    document_type: str
    footer: str | None
    footer_position: str
    options_placement: str
    circle_position: str
    value_placement: str | None
    title: str
    textract_features: list[str]
    key_phrases: list[KeyPhraseGroup]


@dataclass
class RadioOption:
    """One answer of a radio group: the output value and the text printed beside its circle."""

    value: str
    label: str


@dataclass
class RadioField:
    options: list[RadioOption]
    # where the options sit relative to the question text: on the same line after it, above it or below it
    options_placement: str = "after"
    # where the circle is relative to its option text: before it (reading order), after, above or below
    circle_position: str = "before"


@dataclass
class SpecField:
    """Mapping for one schema path."""

    path: str
    label: str = ""
    description: str = ""  # human-facing API description; required on every field
    display_name: str = ""  # short name the API and UIs show for the field; required
    group_label: str = ""  # the question a yes/no pair answers; extraction ignores it
    page: int | None = None  # printed page, for people and tools; extraction ignores it
    type: str = "text"  # how the answer is marked on the page: text | checkbox | radio
    format: str | None = None  # selects a normalizer in forms/normalize.py
    acroform: str | None = None
    options: list[RadioOption] = field(default_factory=list)
    options_placement: str | None = None
    circle_position: str | None = None

    # raw -> output. Keys are radio/checkbox states, or named-button field names.
    acroform_values: dict[str, str] = field(default_factory=dict)
    value_placement: str | None = (
        None  # fallback: read value from adjacent LINE when KV value is empty
    )
    text_fragment_after: str = ""  # printed text after the value, where an `after` value ends
    text_fragment_above: str = (
        ""  # printed text on the line above a `below` value; anchors on its line start
    )
    text_fragment_below: str = (
        ""  # printed text on the line below a `below` value; value ends before it
    )
    row_label: str = (
        ""  # the printed text of a named row (`each`); its fields are read from that row
    )
    each_group: str = ""  # the `each` template this named row came from


@dataclass
class NamedRows:
    """Fixed, labelled rows of one table (an `each` group): found by their printed row label."""

    template: str  # the `each` group ("section.template") these rows came from
    section: str
    page: int | None
    rows: dict[str, str] = field(default_factory=dict)  # row name -> printed row label
    fields: dict[str, tuple[str, str]] = field(default_factory=dict)  # field -> (header, type)


@dataclass
class FieldMappings:
    """The mapping tables shared by RevisionDefinition and FormDefinition."""

    acroform_fields: dict[str, str] = field(default_factory=dict)
    acroform_values: dict[str, dict[str, str]] = field(default_factory=dict)
    textract_fields: dict[str, list[str]] = field(default_factory=dict)
    radios: dict[str, RadioField] = field(default_factory=dict)
    formats: dict[str, str] = field(default_factory=dict)
    types: dict[str, str] = field(default_factory=dict)
    repeating_tables: set[str] = field(default_factory=set)
    textract_table_fields: dict[tuple[str, int], list[str]] = field(default_factory=dict)
    value_placements: dict[str, str] = field(default_factory=dict)
    # schema path -> the printed text that follows its value, so an `after` value ends before it
    text_fragment_after: dict[str, str] = field(default_factory=dict)
    # schema path -> a text fragment on the line above a `below` value; anchors on its line start
    text_fragment_above: dict[str, str] = field(default_factory=dict)
    # schema path -> a text fragment on the line below a `below` value; value ends before it
    text_fragment_below: dict[str, str] = field(default_factory=dict)
    # schema path -> page, for fields looked up by label; restricts a label's matches to that page
    field_pages: dict[str, int] = field(default_factory=dict)
    # named-row tables read by their row labels
    named_rows: list[NamedRows] = field(default_factory=list)
    # repeat ("section.table") -> the field a row must have to exist; other rows are removed
    row_keys: dict[str, str] = field(default_factory=dict)
    # repeats ("section.table") whose instances sit side by side, so reading order is across first
    across_tables: set[str] = field(default_factory=set)
    # the same for a repeat nested in another: (section.parent.child, page) -> {field: ...}, with
    # the paths of every parent row in order
    nested_table_groups: dict[tuple[str, int | None], dict[str, tuple[str, list[str]]]] = field(
        default_factory=dict
    )
    # (section.table, page) -> {field: (label, [path per row])}: repeated rows read from a table
    table_groups: dict[tuple[str, int | None], dict[str, tuple[str, list[str]]]] = field(
        default_factory=dict
    )
    # (section.table, page) -> {group: (header label, [row path prefix])}: yes/no answers typed in a
    # table column; the cell reads "Yes" or "No" and sets the group's yes_checkbox / no_checkbox
    table_yes_no: dict[tuple[str, int | None], dict[str, tuple[str, list[str]]]] = field(
        default_factory=dict
    )
    # yes/no checkbox path -> (question text, option label), read by locating the question's line
    yes_no_fields: dict[str, tuple[str, str]] = field(default_factory=dict)
    # where a checkbox square sits relative to its label: before | after
    circle_position: str = "before"
    # per-revision Textract feature types; set from spec meta
    textract_features: list[str] = field(default_factory=lambda: list(_DEFAULT_TEXTRACT_FEATURES))


@dataclass
class RevisionDefinition(FieldMappings):
    """A single revision of a form, fully self-contained."""

    revision: str = ""
    document_type: str = (
        ""  # explicit key for blueprint matching; defaults to "{form_id} {revision}"
    )
    footer_pattern: re.Pattern[str] | None = None
    footer_position: str = (
        "bottom"  # "top" or "bottom"; which edge of each page to search; required in spec.yaml
    )
    key_phrases: list[KeyPhraseGroup] = field(
        default_factory=list
    )  # per-page phrase groups that uniquely identify this revision
    fields: list[SpecField] = field(default_factory=list)
    section_display_names: dict[str, str] = field(default_factory=dict)  # section id -> name


@dataclass
class FormDefinition(FieldMappings):
    """A form and all its known revisions.

    The mapping attributes (inherited from FieldMappings) are empty on the registry entry
    and populated on the copy returned by `apply_revision`.
    """

    form_id: str = ""
    title: str = ""
    revisions: list[RevisionDefinition] = field(default_factory=list)
    # Union of textract_features across all revisions; populated by the registry.
    # Starts empty; the registry builds it from scratch so the default never bleeds in.
    form_textract_features: list[str] = field(default_factory=list)
