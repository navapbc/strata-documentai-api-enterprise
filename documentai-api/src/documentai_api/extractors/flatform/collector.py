"""Accumulates the values the extraction passes read from a flat form."""

from __future__ import annotations

from documentai_api.extractors.flatform.common import normalize_field_value
from documentai_api.logging import get_logger
from documentai_api.mappings.forms.types import FormDefinition
from documentai_api.utils.form_output import (
    InvalidKey,
    Levels,
    ParsedPath,
    make_is_repeating,
    parse_path,
    raw_store,
)
from documentai_api.utils.geometry import BoundingBox

logger = get_logger(__name__)


class Collector:
    """Accumulates extracted field values and tracks format-invalid paths.

    Owns raw, invalid, nearby, and table_max_idx so the
    extraction passes don't share loose locals through a closure.
    """

    def __init__(self, form: FormDefinition) -> None:
        self.raw: dict[str, dict[Levels, dict[str, str]]] = {}
        self.invalid: set[InvalidKey] = set()
        self.nearby: set[InvalidKey] = set()
        self.table_groups_done: set[str] = set()  # yes/no groups a table column supplied
        self.table_max_idx: dict[tuple[str, str], int] = {}
        # boxes found by pixel (checkbox and radio marks), keyed by schema path
        self.geometry: dict[str, dict[str, float | int]] = {}
        self._is_repeating = make_is_repeating(self.table_max_idx, form.repeating_tables)
        self._seed_table_max_idx(form)

    def _seed_table_max_idx(self, form: FormDefinition) -> None:
        all_paths = (
            list(form.acroform_fields.values())
            + [p for paths in form.textract_fields.values() for p in paths]
            + [p for paths in form.textract_table_fields.values() for p in paths]
        )
        for schema_path in all_paths:
            p = parse_path(schema_path)
            if not p:
                continue
            for depth, idx in enumerate(p.idx):
                key = (p.section, ".".join(p.chain[: depth + 1]))
                self.table_max_idx[key] = max(self.table_max_idx.get(key, 0), idx)

    def store(self, schema_path: str, value: str, fmt_valid: bool = True) -> None:
        p = parse_path(schema_path)
        if not p:
            logger.warning(f"Invalid schema path {schema_path!r}")
            return
        raw_store(self.raw, self.invalid, p, value, fmt_valid)
        if fmt_valid:
            self.invalid.discard((p.section, p.levels, p.field))  # a valid value replaces it

    def store_geometry(self, schema_path: str, page: int, box: BoundingBox) -> None:
        self.geometry[schema_path] = {
            "left": box.Left,
            "top": box.Top,
            "width": box.Width,
            "height": box.Height,
            "page": page,
        }

    def store_cell(self, form: FormDefinition, schema_path: str, text: str) -> None:
        """Normalize a value read from a table cell and store it, unless it is empty."""
        value, fmt_valid = normalize_field_value(form, schema_path, text)
        if value:
            self.store(schema_path, value, fmt_valid)

    def has(self, p: ParsedPath) -> bool:
        """Return True if a value has already been stored at this path."""
        return bool(self.raw.get(p.section, {}).get(p.levels, {}).get(p.field))

    def has_valid(self, p: ParsedPath) -> bool:
        """Return True if a value is stored at this path and it passed its format."""
        return self.has(p) and (p.section, p.levels, p.field) not in self.invalid

    def add_nearby_key(self, p: ParsedPath) -> None:
        self.nearby.add((p.section, p.levels, p.field))
