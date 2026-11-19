"""Output shaping utilities shared by the AcroForm and Textract extraction paths."""

from __future__ import annotations

import itertools
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

# Confidence given to a value that failed its format's normalization.
INVALID_CONFIDENCE = 0.5
# Confidence given to a value recovered from a LINE block via value_placement fallback.
PLACEMENT_FALLBACK_CONFIDENCE = 0.7

# One repeating (or grouping) level of a path: the table name and its row index.
Level = tuple[str, int]
Levels = tuple[Level, ...]

_RawStore = dict[str, dict[Levels, dict[str, str]]]
# (section, levels, field) of a value that failed its format's normalization.
InvalidKey = tuple[str, Levels, str]


@dataclass(frozen=True)
class ParsedPath:
    """A schema path split into its section, its nested table levels and its field."""

    section: str
    levels: Levels
    field: str

    @property
    def chain(self) -> tuple[str, ...]:
        """Table names from the outermost level in."""
        return tuple(name for name, _ in self.levels)

    @property
    def idx(self) -> tuple[int, ...]:
        """Row indices from the outermost level in; sorts rows in reading order."""
        return tuple(i for _, i in self.levels)


def parse_path(schema_path: str) -> ParsedPath | None:
    """Parse a schema path into its components, or None if malformed.

    Read from the right: the last segment is the field, plain (non-numeric) segments after the last
    row index are groups (index 0), and each `<table>.<index>` pair before that is one nested
    level. Without a row index there can be at most one group.
      section.field                          no levels
      section.group.field                    (group, 0)
      section.table.1.field                  (table, 1)
      section.table.1.group.field            (table, 1), (group, 0)
      section.table.1.group.sub.field        (table, 1), (group, 0), (sub, 0)
      section.table.0.child.1.field          (table, 0), (child, 1)
    """
    parts = schema_path.split(".")
    if len(parts) < 2 or any(not part or "[" in part for part in parts):
        return None

    middle = parts[1:-1]
    split = len(middle)
    while split > 0 and not middle[split - 1].isdigit():
        split -= 1
    groups = [(name, 0) for name in middle[split:]]
    if split == 0 and len(groups) > 1:
        return None  # several groups need a row index to hang from

    levels: list[Level] = []
    i = split
    while i >= 2 and middle[i - 1].isdigit() and not middle[i - 2].isdigit():
        levels.insert(0, (middle[i - 2], int(middle[i - 1])))
        i -= 2
    if i != 0:
        return None

    return ParsedPath(section=parts[0], levels=(*levels, *groups), field=parts[-1])


def make_is_repeating(
    table_max_idx: dict[tuple[str, str], int], repeating_tables: set[str]
) -> Callable[[str, tuple[str, ...]], bool]:
    """Build `is_repeating(section, chain)`: whether that table level is a list of rows."""

    def is_repeating(section: str, chain: tuple[str, ...]) -> bool:
        name = ".".join(chain)
        return table_max_idx.get((section, name), 0) > 0 or f"{section}.{name}" in repeating_tables

    return is_repeating


def flat_key(
    section: str,
    levels: Levels,
    field_id: str,
    is_repeating: Callable[[str, tuple[str, ...]], bool],
) -> str:
    """Flat output key: "section.field", "section.table.field" or "section.table[i].child[j].field"."""
    segments = [section]
    for depth, (name, idx) in enumerate(levels):
        chain = tuple(n for n, _ in levels[: depth + 1])
        segments.append(f"{name}[{idx}]" if is_repeating(section, chain) else name)
    segments.append(field_id)
    return ".".join(segments)


def confidence_scores(
    fields_flat: dict[str, str],
    invalid: set[InvalidKey],
    nearby_keys: set[str] | None = None,
) -> list[dict[str, float]]:
    """Confidence per flat output key.

    Returns 1.0, PLACEMENT_FALLBACK_CONFIDENCE for LINE-fallback
    values, or INVALID_CONFIDENCE for values that failed normalization.

    `invalid` holds (section, levels, field) tuples. Whether a level is a list is only known to
    the collapse step, so every flat key the value could have (with and without each "[idx]")
    is marked.
    `nearby_keys` holds flat keys whose value came from a nearby LINE block.
    """
    low: set[str] = set()
    for section, levels, field_id in invalid:
        for bracketed in itertools.product((False, True), repeat=len(levels)):
            segments = [section]
            for (name, idx), with_idx in zip(levels, bracketed, strict=True):
                segments.append(f"{name}[{idx}]" if with_idx else name)
            segments.append(field_id)
            low.add(".".join(segments))

    fallback = nearby_keys or set()
    scores: list[dict[str, float]] = []
    for key in fields_flat:
        if key in low:
            scores.append({key: INVALID_CONFIDENCE})
        elif key in fallback:
            scores.append({key: PLACEMENT_FALLBACK_CONFIDENCE})
        else:
            scores.append({key: 1.0})
    return scores


def raw_store(
    raw: _RawStore,
    invalid: set[InvalidKey],
    p: ParsedPath,
    value: str,
    fmt_valid: bool,
) -> None:
    raw.setdefault(p.section, {}).setdefault(p.levels, {})[p.field] = value
    if not fmt_valid:
        invalid.add((p.section, p.levels, p.field))


def prune_rows(
    raw: _RawStore,
    invalid: set[InvalidKey],
    nearby: set[InvalidKey],
    table_max_idx: dict[tuple[str, str], int],
    row_keys: dict[str, str],
) -> tuple[_RawStore, set[InvalidKey], set[InvalidKey]]:
    """Remove rows that have no value in their table's key field, with everything nested in them.

    `row_keys` maps "section.table" (or "section.table.child") to the field that makes a row
    real. The rows that remain are renumbered, so a list holds only rows that exist, and the
    tables are no longer padded to their registered size. `invalid` and `nearby` are remapped to
    the new row numbers.
    """
    if not row_keys:
        return raw, invalid, nearby

    def table_name(section: str, levels: Levels, depth: int) -> str:
        return f"{section}.{'.'.join(n for n, _ in levels[:depth])}"

    def exists(section: str, levels: Levels, depth: int) -> bool:
        key = row_keys.get(table_name(section, levels, depth))
        if key is None:
            return True
        return bool(raw.get(section, {}).get(levels[:depth], {}).get(key))

    def alive(section: str, levels: Levels) -> bool:
        return all(exists(section, levels, d) for d in range(1, len(levels) + 1))

    # the row numbers that survive in each table, per original parent row
    kept: dict[tuple[str, Levels, str], set[int]] = {}
    for section, records in raw.items():
        for levels in records:
            if not alive(section, levels):
                continue
            for depth, (name, idx) in enumerate(levels):
                if table_name(section, levels, depth + 1) in row_keys:
                    kept.setdefault((section, levels[:depth], name), set()).add(idx)

    def renumber(section: str, levels: Levels) -> Levels:
        out: list[Level] = []
        for depth, (name, idx) in enumerate(levels):
            if table_name(section, levels, depth + 1) in row_keys:
                idx = sorted(kept[(section, levels[:depth], name)]).index(idx)
            out.append((name, idx))
        return tuple(out)

    pruned: _RawStore = {}
    for section, records in raw.items():
        for levels, fields in records.items():
            if alive(section, levels):
                pruned.setdefault(section, {}).setdefault(renumber(section, levels), {}).update(
                    fields
                )

    def remap(keys: set[InvalidKey]) -> set[InvalidKey]:
        return {
            (section, renumber(section, levels), field_id)
            for section, levels, field_id in keys
            if alive(section, levels)
        }

    for name in row_keys:
        section, _, table = name.partition(".")
        table_max_idx[(section, table)] = 0

    return pruned, remap(invalid), remap(nearby)


def collapse_raw(
    raw: _RawStore,
    table_max_idx: dict[tuple[str, str], int],
    repeating_tables: set[str],
) -> tuple[dict[str, Any], dict[str, str]]:
    """Collapse raw {section: {levels: {field: value}}} into (sections_dict, fields_flat).

    A repeating level becomes a list of records (padded to the largest registered index), any other
    level a dict, and nested levels nest inside their parent record.
    """
    is_repeating = make_is_repeating(table_max_idx, repeating_tables)
    sections: dict[str, Any] = {}
    fields_flat: dict[str, str] = {}

    for section_id, records in raw.items():
        section_out: dict[str, Any] = {}
        for levels, fields in records.items():
            node = section_out
            for depth, (name, idx) in enumerate(levels):
                chain = tuple(n for n, _ in levels[: depth + 1])
                if is_repeating(section_id, chain):
                    registered = table_max_idx.get((section_id, ".".join(chain)), 0)
                    rows = node.setdefault(name, [])
                    while len(rows) < max(registered, idx) + 1:
                        rows.append({})
                    node = rows[idx]
                else:
                    node = node.setdefault(name, {})
            for field_id, value in fields.items():
                node[field_id] = value
                fields_flat[flat_key(section_id, levels, field_id, is_repeating)] = value
        if section_out:
            sections[section_id] = section_out

    return sections, fields_flat
