"""Table passes: read fields laid out in Textract table cells.

A table is found by matching a group's field labels against its header row. From there the passes
differ in how rows map to schema paths: plain columns (`match_tables`), repeated rows
(`match_table_groups`), a repeat nested in each row of another (`match_nested_table_groups`) and
fixed rows named by a printed label (`match_named_rows`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TypeVar

from documentai_api.constants.forms import NO_CHECKBOX, YES_CHECKBOX
from documentai_api.extractors.flatform.collector import Collector
from documentai_api.extractors.flatform.common import normalize_field_value
from documentai_api.mappings.forms.types import FormDefinition
from documentai_api.utils.form_output import Levels, parse_path
from documentai_api.utils.strings import normalize_label
from documentai_api.utils.textract_response_parser import TableData, TextractResponseParser

_K = TypeVar("_K")

# a table can start with a few empty or title rows before its header
_HEADER_ROWS_SEARCHED = 4

_SELECTION_PREFIX = re.compile(r"^(NOT_)?SELECTED,?\s*")


# ============================================================================
# Cells
# ============================================================================


def _cell_text(cell: str) -> str:
    """A table cell's text without the selection status Textract prefixes to a box."""
    return _SELECTION_PREFIX.sub("", cell).strip()


def _cell_marked(cell: str) -> bool:
    """Whether a "yes" / "no" option cell carries a mark: a selected box or a typed X on the word."""
    if cell.startswith("SELECTED"):
        return True
    return bool(re.search(r"(?i)(^|\s)x(yes|no)\b", _cell_text(cell)))


def _cell_has_mark(cell: str) -> bool:
    """A mark in a check column: a selected box or a typed X or tick."""
    return cell.startswith("SELECTED") or _cell_text(cell).lower() in ("x", "✓", "✔")


def _row_found(label: str, cell: str) -> bool:
    """Whether a table cell is the printed label of a named row.

    The cell may carry a write-in after the label ("Other Internet"), so the label need only
    start it, on a word boundary.
    """
    wanted, text = normalize_label(label), normalize_label(_cell_text(cell))
    return bool(wanted) and (text == wanted or text.startswith(wanted + " "))


@dataclass
class _DataRows:
    """The rows below a table's header, read by (row, column) with blanks past the edge."""

    rows: list[list[str]]

    def get(self, row: int, col: int) -> str:
        return self.rows[row][col] if row < len(self.rows) and col < len(self.rows[row]) else ""


# ============================================================================
# Finding a table and its columns
# ============================================================================


def find_header_columns(label: str, headers: list[str], partial: bool = True) -> list[int]:
    """Every header cell for `label`.

    An exact match wins, then a cell containing the label, then, if `partial`, (for a rotated
    header Textract shortened) a cell that is a multi-word part of the label. A table with its
    columns repeated side by side has more than one.
    """
    wanted = normalize_label(label)
    if not wanted:
        return []
    norm = [normalize_label(h) for h in headers]
    for hits in (
        [i for i, h in enumerate(norm) if h == wanted],
        [i for i, h in enumerate(norm) if h and wanted in h],
        [i for i, h in enumerate(norm) if partial and len(h.split()) >= 2 and h in wanted],
    ):
        if hits:
            return hits
    return []


def _find_header_column(label: str, headers: list[str], partial: bool = True) -> int | None:
    """The first header cell for `label`, if any."""
    hits = find_header_columns(label, headers, partial)
    return hits[0] if hits else None


def _use_partial(labels: dict[_K, str]) -> bool:
    """Whether a shortened header cell may match: only when other columns pin the table down."""
    return len(labels) >= 2


def _score_header_row(
    labels: dict[_K, str], headers: list[str], partial: bool
) -> tuple[int, dict[_K, int]]:
    """Count how many labels have a matching header cell; return (hit_count, name->col map)."""
    columns: dict[_K, int] = {}
    for name, label in labels.items():
        col = _find_header_column(label, headers, partial=partial)
        if col is not None and col not in columns.values():
            columns[name] = col
    return len(columns), columns


def _best_header_row(
    table: TableData, labels: dict[_K, str]
) -> tuple[int, dict[_K, int], int] | None:
    """The header row of `table` that matches the most of `labels`, or None if too few match.

    Returns (header_i, name->col, hit_count). The first of the table's first rows wins a tie, and
    at least min(2, len(labels)) labels must match.
    """
    partial = _use_partial(labels)
    best: tuple[int, dict[_K, int], int] | None = None
    for header_i, headers in enumerate(table.rows[:_HEADER_ROWS_SEARCHED]):
        hits, columns = _score_header_row(labels, headers, partial)
        if best is None or hits > best[2]:
            best = (header_i, columns, hits)
    if best is None or best[2] < min(2, len(labels)):
        return None
    return best


def _find_best_table(
    doc: TextractResponseParser, page: int | None, labels: dict[_K, str]
) -> tuple[TableData, int, dict[_K, int]] | None:
    """The table and header row that matches the most of `labels`, or None.

    Searches every table on `page` (all pages when page is None); the first table with the
    best match wins a tie. Returns (table, header_i, name->col).
    """
    best: tuple[TableData, int, dict[_K, int], int] | None = None
    for table in doc.table_list:
        if page is not None and table.page != page:
            continue
        found = _best_header_row(table, labels)
        if found is not None and (best is None or found[2] > best[3]):
            best = (table, *found)
    if best is None:
        return None
    return best[0], best[1], best[2]


# ============================================================================
# Passes
# ============================================================================


def match_tables(form: FormDefinition, doc: TextractResponseParser, collector: Collector) -> None:
    """Table pass: fill fields from Textract table cells, one column per label."""
    for (label, col), schema_paths in form.textract_table_fields.items():
        matches = doc.tables.get((label, col))
        if not matches:
            continue
        col_values = matches[0]  # first table matching this header/col

        for row_i, schema_path in enumerate(schema_paths):
            if row_i >= len(col_values):
                continue
            value = col_values[row_i]
            if not value:
                continue
            value, fmt_valid = normalize_field_value(form, schema_path, value)
            collector.store(schema_path, value, fmt_valid)


def _read_yes_no_column(
    collector: Collector, prefixes: list[str], headers: list[str], rows: _DataRows, col: int
) -> None:
    """Read a yes/no group's answers down one table column.

    Where the header has a blank cell beside it over printed "yes" / "no" cells, each row has two
    option cells and the marked one is the answer. Otherwise the cell holds the typed answer,
    "Yes" or "No".
    """
    has_option_cells = (
        col + 1 < len(headers)
        and not normalize_label(headers[col + 1])
        and any(_cell_text(rows.get(r, col + 1)).lower() == "no" for r in range(len(rows.rows)))
    )
    for row_i, prefix in enumerate(prefixes):
        if has_option_cells:
            yes, no = _cell_marked(rows.get(row_i, col)), _cell_marked(rows.get(row_i, col + 1))
        else:
            answer = _cell_text(rows.get(row_i, col)).lower()
            yes, no = answer == "yes", answer == "no"
        if yes or no:
            collector.store(f"{prefix}.{YES_CHECKBOX}", str(yes).lower())
            collector.store(f"{prefix}.{NO_CHECKBOX}", str(no).lower())
            collector.table_groups_done.add(prefix)


def match_table_groups(
    form: FormDefinition, doc: TextractResponseParser, collector: Collector
) -> None:
    """Repeated-row pass: read a group's rows from the table on its page that carries its labels.

    The header row is the one of the table's first rows that matches the most of the group's
    labels (a table can start with an empty row), and at least two when the group has two or
    more. A field's column is its label's header cell; data rows below it map to the group's row
    indices in order. A yes/no group is read as described in `_read_yes_no_column`.
    """
    for key in set(form.table_groups) | set(form.table_yes_no):
        page = key[1]
        text_fields = form.table_groups.get(key, {})
        yes_no = form.table_yes_no.get(key, {})
        # a column is keyed (name, is_yes_no): a text field and a yes/no group may share a name
        labels: dict[tuple[str, bool], str] = {
            (name, False): label for name, (label, _) in text_fields.items()
        }
        labels.update({(name, True): label for name, (label, _) in yes_no.items()})

        result = _find_best_table(doc, page, labels)
        if result is None:
            continue
        table, header_i, columns = result
        headers = table.rows[header_i]
        rows = _DataRows(table.rows[header_i + 1 :])

        for (name, is_yes_no), col in columns.items():
            if is_yes_no:
                _read_yes_no_column(collector, yes_no[name][1], headers, rows, col)
                continue
            for row_i, schema_path in enumerate(text_fields[name][1]):
                collector.store_cell(form, schema_path, _cell_text(rows.get(row_i, col)))


def match_nested_table_groups(
    form: FormDefinition, doc: TextractResponseParser, collector: Collector
) -> None:
    """Nested repeat pass: rows of a repeat inside each row of another, read from tables.

    Each parent row takes the next table on the page that carries the group's labels, in page
    order. Where a label sits in several header cells, the table has its columns side by side in
    blocks: the rows of the first block come first, then those of the next.
    """
    for (_, page), fields in form.nested_table_groups.items():
        labels = {name: label for name, (label, _) in fields.items()}
        partial = _use_partial(labels)

        tables: list[tuple[TableData, int]] = []
        for table in doc.table_list:
            if page is not None and table.page != page:
                continue
            found = _best_header_row(table, labels)
            if found is not None:
                tables.append((table, found[0]))

        # the paths of each parent row, per field, in row order
        parents: dict[Levels, dict[str, list[str]]] = {}
        for name, (_, paths) in fields.items():
            for schema_path in paths:
                parsed = parse_path(schema_path)
                if parsed is not None:
                    parents.setdefault(parsed.levels[:-1], {}).setdefault(name, []).append(
                        schema_path
                    )

        for k, parent in enumerate(sorted(parents, key=lambda levels: [i for _, i in levels])):
            if k >= len(tables):
                break
            table, header_i = tables[k]
            headers, data = table.rows[header_i], table.rows[header_i + 1 :]
            for name, paths in parents[parent].items():
                for block, col in enumerate(find_header_columns(labels[name], headers, partial)):
                    for r, row in enumerate(data):
                        idx = block * len(data) + r
                        if idx >= len(paths) or col >= len(row):
                            continue
                        collector.store_cell(form, paths[idx], _cell_text(row[col]))


def match_named_rows(
    form: FormDefinition, doc: TextractResponseParser, collector: Collector
) -> None:
    """Named-row pass: read a table's fixed, labelled rows by the label printed in each row.

    The table is the one on the page whose header row matches the most of the group's field
    labels. A row is the one with a cell holding the row's label; a field's cell is in the first
    column to the right of that label whose header matches the field (so two blocks side by
    side in one table are told apart). A checkbox field is the mark in the cell beside the label,
    on the side the form's checkboxes sit.
    """
    side = -1 if form.circle_position == "before" else 1
    for group in form.named_rows:
        wanted = {name: label for name, (label, kind) in group.fields.items() if kind != "checkbox"}
        result = _find_best_table(doc, group.page, wanted)
        if result is None:
            continue
        table, header_i, _ = result
        headers = table.rows[header_i]

        for row_name, row_label in group.rows.items():
            found = next(
                (
                    (r, c)
                    for r, row in enumerate(table.rows)
                    if r > header_i
                    for c, cell in enumerate(row)
                    if _row_found(row_label, cell)
                ),
                None,
            )
            if found is None:
                continue
            r, label_col = found
            row = table.rows[r]
            for field_name, (label, kind) in group.fields.items():
                path = f"{group.section}.{row_name}.{field_name}"
                if kind == "checkbox":
                    beside = label_col + side
                    if 0 <= beside < len(row):
                        collector.store(path, str(_cell_has_mark(row[beside])).lower())
                    continue
                col = _find_header_column(label, headers[label_col + 1 :], _use_partial(wanted))
                if col is None or label_col + 1 + col >= len(row):
                    continue
                collector.store_cell(form, path, _cell_text(row[label_col + 1 + col]))
