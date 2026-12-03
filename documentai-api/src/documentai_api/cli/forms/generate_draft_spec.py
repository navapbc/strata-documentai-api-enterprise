"""CLI to generate a draft form spec YAML for a blank PDF, to be checked by hand.

Usage:
    uv run --extra cli-textract form generate-draft-spec path/to/blank.pdf

Reads config.toml from the same directory as the PDF and writes spec.yaml next to it. It refuses to
run if spec.yaml already exists, so a checked file is never overwritten: delete it to regenerate.
Once checked, spec.yaml is the form's definition: the registry loads every spec.yaml it finds.

Source, chosen by the PDF:
  - AcroForm widgets, if the PDF is fillable: one entry per text widget, checkbox widget and
    radio group, with acroform / acroform_values (and options for radios). No Textract needed.
  - Otherwise the Textract snapshot (textract.json.gz or textract.json, next to the PDF).

Every entry has page, label, description, display_name, and type; acroform and acroform_values are included for
fillable PDFs. The description and display_name start as copies of the label: rewrite the description as the
plain-language meaning of the field and the display_name as the short name UIs show; the loader
requires both and the API returns them.

Field rules (Textract snapshot):
  - KEY_VALUE key with empty/text value            -> text field
  - KEY_VALUE key whose value is SELECTION_ELEMENT -> checkbox inside a checkbox_group
  - TABLE header columns + data rows               -> text field at section.table.N.col_slug
  - Section prefix from nearest LAYOUT_SECTION_HEADER above the field (by Top).
"""

from __future__ import annotations

import gzip
import json
import logging
import re
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any

import trp  # type: ignore[import-untyped]
import typer

from documentai_api.utils.acro import AcroItem, WidgetKind, read_acroform_widgets

app = typer.Typer()

_SNAPSHOT_FILENAME = "textract.json.gz"
_OUTPUT_FILENAME = "spec.yaml"
_LAYOUT_SECTION_TYPES = {"LAYOUT_SECTION_HEADER", "LAYOUT_TITLE"}
_LAYOUT_SKIPPED_TYPES = {
    "LAYOUT_TABLE",
    "LAYOUT_HEADER",
    "LAYOUT_FOOTER",
    "LAYOUT_PAGE_NUMBER",
    "LAYOUT_FIGURE",
}
_READING_ROW = 0.006  # boxes whose tops differ by less than this share a row
_META_KEYS = ("revision", "title", "document_type", "footer", "footer_position", "circle_position")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9]+", "_", text)
    return text.strip("_")[:60]


def _group_segment(name: str) -> str:
    """Path segment(s) for a checkbox group: dotted names nest, others get a group_ prefix."""
    return name if "." in name else f"group_{name}"


def _cb_group_key(path: str) -> str:
    """Group portion of a checkbox path: everything between the section and the leaf."""
    return ".".join(path.split(".")[1:-1])


def _load_config(pdf_path: Path) -> dict[str, Any]:
    config_path = pdf_path.parent / "config.toml"
    if not config_path.exists():
        raise FileNotFoundError(f"config.toml not found at {config_path}")
    with config_path.open("rb") as f:
        return tomllib.load(f)


def _load_snapshot(pdf_path: Path) -> list[dict[str, Any]]:
    gz = pdf_path.parent / _SNAPSHOT_FILENAME
    plain = pdf_path.parent / "textract.json"
    if gz.exists():
        with gzip.open(gz, "rb") as f:
            data = json.loads(f.read())
    elif plain.exists():
        with plain.open() as f:
            data = json.load(f)
    else:
        raise FileNotFoundError(f"No textract snapshot found at {gz} or {plain}")
    return list(data["pages"])


# ---------------------------------------------------------------------------
# Section header resolution
# ---------------------------------------------------------------------------


def _resolve_children_text(block: dict[str, Any], block_by_id: dict[str, Any]) -> str:
    parts = []
    for rel in block.get("Relationships", []):
        if rel["Type"] == "CHILD":
            for cid in rel["Ids"]:
                t = block_by_id.get(cid, {}).get("Text", "")
                if t:
                    parts.append(t)
    return " ".join(parts)


def _build_section_index(blocks: list[dict[str, Any]]) -> list[tuple[float, str, str]]:
    """Return [(top, section_slug, heading_text), ...] sorted by top."""
    block_by_id = {b["Id"]: b for b in blocks}
    sections: list[tuple[float, str, str]] = []
    for b in blocks:
        if b["BlockType"] not in _LAYOUT_SECTION_TYPES:
            continue
        text = _resolve_children_text(b, block_by_id) or b.get("Text", "")
        if not text:
            continue
        top = b.get("Geometry", {}).get("BoundingBox", {}).get("Top", 0.0)
        sections.append((top, _slugify(text), " ".join(text.split())))
    return sorted(sections)


def _nearest_section(top: float, sections: list[tuple[float, str, str]], fallback: str) -> str:
    result = fallback
    for s_top, slug, _ in sections:
        if s_top <= top + 0.01:
            result = slug
        else:
            break
    return result


# ---------------------------------------------------------------------------
# Entry
# ---------------------------------------------------------------------------


@dataclass
class _Entry:
    label: str
    path: str
    type: str
    page: int
    textract_key: str
    generated: str = "auto"
    section_title: str = ""
    textract_source: str = "kv"
    textract_column: int | None = None  # 1-based, set when textract_source == "table"
    options: list[tuple[str, str]] = field(default_factory=list)  # radio: (value, label)
    acroform: str | None = None  # AcroForm field name, when the PDF is fillable
    acroform_values: dict[str, str] = field(default_factory=dict)  # output value -> widget state


_YES_NO_LABELS = {"yes", "no", "y", "n", "true", "false"}


def _group_name_from_lines(
    blocks: list[dict[str, Any]], group_bids: list[str], block_by_id: dict[str, Any]
) -> str | None:
    """Return a slug derived from the nearest LINE above the first checkbox in the group.

    Skips LINE blocks whose text is a yes/no noise label or a checkbox label.
    """
    cb_label_texts: set[str] = set()
    for bid in group_bids:
        b = block_by_id[bid]
        child_ids = [
            i for r in b.get("Relationships", []) if r["Type"] == "CHILD" for i in r["Ids"]
        ]
        text = (
            " ".join(block_by_id[i].get("Text", "") for i in child_ids if i in block_by_id)
            .strip()
            .lower()
        )
        if text:
            cb_label_texts.add(text)

    first_top = min(block_by_id[bid]["Geometry"]["BoundingBox"]["Top"] for bid in group_bids)
    best: tuple[float, str] | None = None
    for b in blocks:
        if b["BlockType"] != "LINE":
            continue
        text = b.get("Text", "").strip()
        if not text or text.lower() in _YES_NO_LABELS or text.lower() in cb_label_texts:
            continue
        top = b["Geometry"]["BoundingBox"]["Top"]
        if top >= first_top:
            continue
        if best is None or top > best[0]:
            best = (top, text)
    return _slugify(best[1])[:40] if best else None


def _layout_groups(blocks: list[dict[str, Any]], wanted: set[str]) -> list[list[str]]:
    """Group checkbox key ids by walking Textract's layout in reading order.

    A run of checkboxes belongs together until a text line or non-checkbox key/value interrupts it,
    or the layout block ends. Boxes inside tables, headers and footers are not visited.
    Uses Textractor (extra: cli-textract), which also reads the layout; trp ignores LAYOUT blocks.
    """
    from textractor.entities.document import Document  # type: ignore[import-untyped]
    from textractor.entities.key_value import KeyValue  # type: ignore[import-untyped]
    from textractor.entities.layout import Layout  # type: ignore[import-untyped]

    root = logging.getLogger()
    previous_level = root.level
    root.setLevel(logging.ERROR)  # Textractor warns about every block without a bounding box
    try:
        page = Document.open({"Blocks": blocks, "DocumentMetadata": {"Pages": 1}}).pages[0]
    finally:
        root.setLevel(previous_level)

    def leaves(layout: Any) -> list[tuple[float, float, str | None]]:
        """(top, left, box id or None for text) for each line / key-value under a layout."""
        out: list[tuple[float, float, str | None]] = []
        for child in layout.children:
            if isinstance(child, Layout):
                out.extend(leaves(child))
            elif isinstance(child, KeyValue):
                is_box = child.contains_checkbox and child.id in wanted
                if is_box or not child.contains_checkbox:
                    out.append((child.bbox.y, child.bbox.x, child.id if is_box else None))
            elif type(child).__name__ == "Line":
                out.append((child.bbox.y, child.bbox.x, None))
        return out

    groups: list[list[str]] = []
    for layout in page.layouts:
        if layout.layout_type in _LAYOUT_SKIPPED_TYPES:
            continue
        current: list[str] = []
        for _, _, box_id in sorted(
            leaves(layout), key=lambda t: (round(t[0] / _READING_ROW), t[1])
        ):
            if box_id is not None:
                current.append(box_id)
            elif current:
                groups.append(current)
                current = []
        if current:
            groups.append(current)
    return groups


def _unwalked_groups(blocks: list[dict[str, Any]], box_ids: list[str]) -> list[list[str]]:
    """Group checkbox key ids the layout walk did not visit (inside tables, panels).

    Consecutive boxes (top to bottom, left to right) stay together unless a text line that is not
    a checkbox label sits between them.
    """
    block_by_id = {b["Id"]: b for b in blocks}
    box_labels: set[str] = set()
    for bid in box_ids:
        child_ids = [
            i
            for r in block_by_id[bid].get("Relationships", [])
            if r["Type"] == "CHILD"
            for i in r["Ids"]
        ]
        box_labels.add(
            " ".join(block_by_id[i].get("Text", "") for i in child_ids if i in block_by_id)
            .strip()
            .lower()
        )
    line_tops = sorted(
        b["Geometry"]["BoundingBox"]["Top"]
        for b in blocks
        if b["BlockType"] == "LINE" and b.get("Text", "").strip().lower() not in box_labels
    )

    def top(bid: str) -> float:
        return float(block_by_id[bid]["Geometry"]["BoundingBox"]["Top"])

    groups: list[list[str]] = []
    for bid in sorted(
        box_ids, key=lambda b: (top(b), block_by_id[b]["Geometry"]["BoundingBox"]["Left"])
    ):
        if groups and not any(top(groups[-1][-1]) < lt < top(bid) + 0.01 for lt in line_tops):
            groups[-1].append(bid)
        else:
            groups.append([bid])
    return groups


def _checkbox_groups(blocks: list[dict[str, Any]]) -> dict[str, tuple[int, str]]:
    """Return {kv_block_id: (group_index, group_name)} for all checkbox KEY_VALUE_SET blocks."""
    block_by_id = {b["Id"]: b for b in blocks}
    sel_ids = {b["Id"] for b in blocks if b["BlockType"] == "SELECTION_ELEMENT"}
    if not sel_ids:
        return {}

    items: list[tuple[float, str]] = []  # (top, kv_id)
    for b in blocks:
        if b["BlockType"] != "KEY_VALUE_SET" or "KEY" not in b.get("EntityTypes", []):
            continue
        val_id = next(
            (r["Ids"][0] for r in b.get("Relationships", []) if r["Type"] == "VALUE"), None
        )
        if not val_id:
            continue
        val = block_by_id.get(val_id)
        if not val:
            continue
        child_ids = [
            i for r in val.get("Relationships", []) if r["Type"] == "CHILD" for i in r["Ids"]
        ]
        if not any(i in sel_ids for i in child_ids):
            continue
        top = b["Geometry"]["BoundingBox"]["Top"]
        items.append((top, b["Id"]))

    if not items:
        return {}
    if len(items) == 1:
        return {items[0][1]: (0, "group_0")}

    items.sort()
    wanted = {bid for _, bid in items}
    merged = _layout_groups(blocks, wanted)
    # Boxes the layout walk can't see (inside tables, panels) become singletons in reading order;
    # the row merge below then joins the ones that share a row.
    covered = {bid for group in merged for bid in group}
    merged += _unwalked_groups(blocks, [bid for _, bid in items if bid not in covered])

    # Row-proximity merge: combine adjacent groups where all items fall within the same row bucket
    row_bucket = 0.01
    row_merged: list[list[str]] = [merged[0]]
    for g in merged[1:]:
        prev = row_merged[-1]
        all_tops = [block_by_id[bid]["Geometry"]["BoundingBox"]["Top"] for bid in prev + g]
        if max(all_tops) - min(all_tops) <= row_bucket:
            row_merged[-1] = prev + g
        else:
            row_merged.append(g)

    # Duplicate-label split: within each merged group, start a new sub-group on first repeated label
    def _key_text(bid: str) -> str:
        b = block_by_id[bid]
        child_ids = [
            i for r in b.get("Relationships", []) if r["Type"] == "CHILD" for i in r["Ids"]
        ]
        return (
            " ".join(block_by_id[i].get("Text", "") for i in child_ids if i in block_by_id)
            .strip()
            .lower()
        )

    final: list[list[str]] = []
    for group in row_merged:
        # sort by top so we walk in reading order
        ordered = sorted(group, key=lambda bid: block_by_id[bid]["Geometry"]["BoundingBox"]["Top"])
        seen: set[str] = set()
        current: list[str] = []
        for bid in ordered:
            label = _key_text(bid)
            if label in seen:
                final.append(current)
                current = []
                seen = set()
            seen.add(label)
            current.append(bid)
        if current:
            final.append(current)

    # Sort groups by (topmost row, leftmost position) so numbering follows reading order
    def _group_sort_key(g: list[str]) -> tuple[float, float]:
        tops = [block_by_id[bid]["Geometry"]["BoundingBox"]["Top"] for bid in g]
        min_top = min(tops)
        # Use left of the topmost element(s) as tiebreaker
        top_lefts = [
            block_by_id[bid]["Geometry"]["BoundingBox"]["Left"]
            for bid in g
            if abs(block_by_id[bid]["Geometry"]["BoundingBox"]["Top"] - min_top) < 0.005
        ]
        return (min_top, min(top_lefts))

    final.sort(key=_group_sort_key)

    result: dict[str, tuple[int, str]] = {}
    group_name_counts: dict[str, int] = {}
    for gidx, group in enumerate(final):
        raw = _group_name_from_lines(blocks, group, block_by_id) or f"group_{gidx}"
        n = group_name_counts.get(raw, 0)
        group_name_counts[raw] = n + 1
        name = raw if n == 0 else f"{raw}_{n + 1}"
        for bid in group:
            result[bid] = (gidx, name)
    return result


# ---------------------------------------------------------------------------
# Per-page extraction
# ---------------------------------------------------------------------------


def _extract_page(
    page_num: int,
    blocks: list[dict[str, Any]],
) -> tuple[list[_Entry], list[str]]:
    block_by_id = {b["Id"]: b for b in blocks}
    sections = _build_section_index(blocks)
    fallback = f"page_{page_num}"
    cb_groups = _checkbox_groups(blocks)

    doc = trp.Document({"Blocks": blocks, "DocumentMetadata": {"Pages": 1}})
    trp_page = doc.pages[0]

    path_counts: dict[str, int] = {}

    def _unique(base: str) -> str:
        n = path_counts.get(base, 0)
        path_counts[base] = n + 1
        return base if n == 0 else f"{base}_{n}"

    entries: list[_Entry] = []

    row_bucket = 0.006

    def _reading_key(f: Any) -> tuple[float, float]:
        bb = f.key.geometry.boundingBox
        return (round(bb.top / row_bucket) * row_bucket, bb.left)

    sorted_fields = sorted(
        (f for f in trp_page.form.fields if f.key and f.key.text.strip()),
        key=_reading_key,
    )

    for f in sorted_fields:
        key_text = f.key.text.strip()
        top = f.key.geometry.boundingBox.top
        section = _nearest_section(top, sections, fallback)
        slug = _slugify(key_text)

        is_checkbox = False
        kv_id = f.key.block.get("Id", "") if hasattr(f.key, "block") else ""
        if f.value:
            for rel in f.value.block.get("Relationships", []):
                if rel["Type"] == "CHILD":
                    for cid in rel["Ids"]:
                        if block_by_id.get(cid, {}).get("BlockType") == "SELECTION_ELEMENT":
                            is_checkbox = True
                            break

        if is_checkbox:
            group_info = cb_groups.get(kv_id)
            group_suffix = _group_segment(group_info[1]) if group_info is not None else "group_0"
            path = _unique(f"{section}.{group_suffix}.{slug}_checkbox")
            field_type = "checkbox"
        else:
            path = _unique(f"{section}.{slug}")
            field_type = "text"

        entries.append(
            _Entry(label=key_text, path=path, type=field_type, page=page_num, textract_key=key_text)
        )

    notes: list[str] = []

    # Re-sort so checkboxes within each group are contiguous, ordered by group_idx
    if any(c.type == "checkbox" for c in entries):
        cb_by_group: dict[str, list[_Entry]] = {}
        for c in entries:
            if c.type == "checkbox":
                g = _cb_group_key(c.path)
                cb_by_group.setdefault(g, []).append(c)

        # Order groups by their group_idx from cb_groups
        def _group_idx_for_name(name: str) -> int:
            for gidx, gname in cb_groups.values():
                if _group_segment(gname) == name:
                    return gidx
            return 999

        sorted_groups = sorted(cb_by_group.keys(), key=_group_idx_for_name)
        reordered: list[_Entry] = []
        inserted: set[str] = set()
        for c in entries:
            if c.type != "checkbox":
                reordered.append(c)
            else:
                g = _cb_group_key(c.path)
                if g not in inserted:
                    reordered.extend(cb_by_group[g])
                    inserted.add(g)
        # Ensure any groups not yet inserted (shouldn't happen) are appended
        for g in sorted_groups:
            if g not in inserted:
                reordered.extend(cb_by_group[g])
        entries = reordered

    titles = {slug: title for _, slug, title in sections}
    for c in entries:
        c.section_title = titles.get(c.path.split(".")[0], "")

    return entries, notes


# ---------------------------------------------------------------------------
# YAML writer
# ---------------------------------------------------------------------------


def _yaml_str(value: str) -> str:
    """Always double-quoted, with inner double-quotes escaped."""
    return json.dumps(value)


def _write_yaml(
    output: Path, config: dict[str, Any], entries: list[_Entry], dry_run: bool = False
) -> None:
    lines: list[str] = []

    lines.append("meta:")
    lines.append(f"  form_slug: {_yaml_str(config['form_slug'])}")
    if config.get("form_name"):
        lines.append(f"  form_name: {_yaml_str(config['form_name'])}")
    lines.extend(f"  {key}: {_yaml_str(str(config[key]))}" for key in _META_KEYS if key in config)

    lines.append("")
    lines.append("sections:")

    # Group entries by section, then by group (middle path component for checkboxes)
    # section -> group_or_none -> [_Entry]
    sections: dict[str, dict[str, list[_Entry]]] = {}
    section_pages: dict[str, int] = {}
    for e in entries:
        parts = e.path.split(".")
        section = parts[0]
        sections.setdefault(section, {})
        section_pages.setdefault(section, e.page)
        if e.type == "checkbox" and len(parts) >= 3:
            group = parts[1]  # e.g. "group_housing_type"
        else:
            group = ""
        sections[section].setdefault(group, []).append(e)

    for section, groups in sections.items():
        page = section_pages[section]
        lines.append(f"  {section}:")
        title = next((e.section_title for e in entries if e.path.split(".")[0] == section), "")
        lines.append(
            f"    display_name: {_yaml_str(title or section.replace('_', ' ').capitalize())}"
        )
        lines.append(f"    page: {page}")
        lines.append("    fields:")

        for group, group_entries in groups.items():
            if group:  # checkbox_group
                lines.append(f"      {group}:")
                lines.append("        type: checkbox_group")
                lines.append("        fields:")
                for e in group_entries:
                    slug = e.path.split(".")[-1].removesuffix("_checkbox")
                    lines.append(
                        f"          {slug}: {{label: {_yaml_str(e.label)}, "
                        f"description: {_yaml_str(e.label)}, display_name: {_yaml_str(e.label)}}}"
                    )
            else:
                for e in group_entries:
                    slug = e.path.split(".")[-1]
                    if (
                        e.type == "text"
                        and e.acroform is None
                        and not e.acroform_values
                        and not e.options
                    ):
                        lines.append(
                            f"      {slug}: {{label: {_yaml_str(e.label)}, "
                            f"description: {_yaml_str(e.label)}, display_name: {_yaml_str(e.label)}}}"
                        )
                    else:
                        lines.append(f"      {slug}:")
                        lines.append(f"        label: {_yaml_str(e.label)}")
                        lines.append(f"        description: {_yaml_str(e.label)}")
                        lines.append(f"        display_name: {_yaml_str(e.label)}")
                        if e.type != "text":
                            lines.append(f"        type: {e.type}")
                        if e.options:
                            opts = ", ".join(
                                f"{{value: {_yaml_str(v)}, label: {_yaml_str(lbl)}}}"
                                for v, lbl in e.options
                            )
                            lines.append(f"        options: [{opts}]")
                        if e.acroform is not None:
                            lines.append(f"        acroform: {_yaml_str(e.acroform)}")
                        if e.acroform_values:
                            vals = ", ".join(
                                f"{_yaml_str(k)}: {_yaml_str(v)}"
                                for k, v in e.acroform_values.items()
                            )
                            lines.append(f"        acroform_values: {{{vals}}}")
        lines.append("")

    text = "\n".join(lines)
    if dry_run:
        typer.echo(text)
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# AcroForm path: fillable PDFs are read from their widgets (no Textract, no LLM)
# ---------------------------------------------------------------------------


def _parse_skip_pages(entries: list[Any]) -> set[int]:
    """1-based page numbers from skip_pages entries such as "3" or "10-11"."""
    pages: set[int] = set()
    for entry in entries:
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", str(entry).strip())
        if match:
            start = int(match.group(1))
            pages.update(range(start, int(match.group(2) or start) + 1))
    return pages


def _item_order(item: AcroItem) -> tuple[int, float]:
    """Reading order: top to bottom (PDF y grows upward), then left to right."""
    rect = item.rect or (item.kids[0][1] if item.kids else (0.0, 0.0, 0.0, 0.0))
    return (round(-rect[3] / 4), rect[0])


def _looks_garbled(text: str) -> bool:
    """Some PDFs store text one glyph at a time, so extraction yields 'B r i ng , f ax'."""
    tokens = text.split()
    return len(tokens) >= 3 and sum(len(t) <= 2 for t in tokens) / len(tokens) > 0.5


def _clean_name(name: str) -> str:
    """A readable label from an AcroForm field name: no control characters or numeric suffix."""
    cleaned = " ".join(re.sub(r"[\x00-\x1f]+", " ", name).split())
    return re.sub(r"[_ ]\d+$", "", cleaned)


def _acro_label(item: AcroItem) -> tuple[str, bool]:
    """(label, guessed). Prefer the tooltip, then readable printed text, then the field name."""
    tooltip = " ".join(item.tooltip.split())
    if tooltip:
        return tooltip, False
    printed = " ".join(item.label.split())
    if printed and not _looks_garbled(printed):
        return printed, False
    return _clean_name(item.full_name) or item.full_name, True


def _radio_options(item: AcroItem) -> tuple[list[tuple[str, str]], dict[str, str], bool]:
    """(options, value -> widget state, whether a label had to be guessed) for a radio group."""
    options: list[tuple[str, str]] = []
    values: dict[str, str] = {}
    guessed = False
    for on_state, _, option_label in item.kids:
        text = " ".join(option_label.split())
        if not text or _looks_garbled(text):
            text, guessed = _clean_name(on_state.lstrip("/")) or on_state.lstrip("/"), True
        if text in values:
            text, guessed = f"{text} {on_state.lstrip('/')}", True
        options.append((text, text))
        values[text] = on_state
    return options, values, guessed


def _acroform_entries(widgets: dict[int, list[AcroItem]], skip_pages: set[int]) -> list[_Entry]:
    """One entry per text widget, checkbox widget and radio group, in reading order per page."""
    entries: list[_Entry] = []
    path_counts: dict[str, int] = {}

    def unique(base: str) -> str:
        n = path_counts.get(base, 0)
        path_counts[base] = n + 1
        return base if n == 0 else f"{base}_{n}"

    for page_idx in sorted(widgets):
        page = page_idx + 1
        if page in skip_pages:
            continue
        for item in sorted(widgets[page_idx], key=_item_order):
            label, guessed = _acro_label(item)
            generated = "auto:review" if guessed else "auto"
            path = unique(f"page_{page}.{_slugify(label) or _slugify(item.full_name) or 'field'}")
            entry = _Entry(
                label=label,
                path=path,
                type="text",
                page=page,
                textract_key="",
                generated=generated,
                acroform=item.full_name,
            )
            if item.kind is WidgetKind.RADIO_GROUP:
                entry.type = "radio"
                entry.options, entry.acroform_values, guessed = _radio_options(item)
                if guessed:
                    entry.generated = "auto:review"
            elif item.kind is WidgetKind.CHECKBOX:
                entry.type = "checkbox"
                entry.acroform_values = {"true": item.on_state or "/Yes"}
            entries.append(entry)
    return entries


def _generate_from_acroform(
    pdf_path: Path,
    config: dict[str, Any],
    widgets: dict[int, list[AcroItem]],
    dry_run: bool = False,
) -> None:
    entries = _acroform_entries(widgets, _parse_skip_pages(config.get("skip_pages", [])))
    output = (pdf_path.parent / _OUTPUT_FILENAME).resolve()

    typer.echo(f"Form:    {config.get('form_name', config.get('form_slug', '?'))}")
    typer.echo("Source:  AcroForm widgets")
    typer.echo(f"Output:  {output}")
    per_page: dict[int, int] = {}
    for entry in entries:
        per_page[entry.page] = per_page.get(entry.page, 0) + 1
    for page, count in sorted(per_page.items()):
        typer.echo(f"  Page {page}: {count} entries")
    typer.echo(f"  Total: {len(entries)} entries")
    _write_yaml(output, config, entries, dry_run)
    if not dry_run:
        typer.echo(typer.style(f"Done -> {output}", fg=typer.colors.GREEN))


@app.command()
def main(
    pdf_path: Annotated[Path, typer.Argument(help="Path to the blank PDF.")],
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print spec.yaml to stdout instead of writing it.")
    ] = False,
) -> None:
    """Generate a draft spec.yaml from the PDF's AcroForm widgets if it has them, else from a Textract snapshot."""
    if not pdf_path.exists():
        typer.echo(
            typer.style(f"  ERROR: file not found: {pdf_path}", fg=typer.colors.RED), err=True
        )
        raise typer.Exit(1)

    existing = pdf_path.parent / _OUTPUT_FILENAME
    if not dry_run and existing.exists():
        typer.echo(
            typer.style(
                f"  ERROR: {existing} already exists; delete it to regenerate.",
                fg=typer.colors.RED,
            ),
            err=True,
        )
        raise typer.Exit(1)

    try:
        config = _load_config(pdf_path)
    except FileNotFoundError as e:
        typer.echo(typer.style(f"  ERROR: {e}", fg=typer.colors.RED), err=True)
        raise typer.Exit(1) from None
    missing = [key for key in ("form_slug", "revision", "document_type") if not config.get(key)]
    if missing:
        typer.echo(
            typer.style(
                f"  ERROR: config.toml is missing {', '.join(missing)}", fg=typer.colors.RED
            ),
            err=True,
        )
        raise typer.Exit(1)

    try:
        widgets = read_acroform_widgets(pdf_path)
    except Exception as e:  # unreadable PDF: say so, not a traceback
        typer.echo(
            typer.style(f"  ERROR: cannot read {pdf_path.name}: {e}", fg=typer.colors.RED), err=True
        )
        raise typer.Exit(1) from None
    if widgets:  # fillable PDF: the widgets are the source
        _generate_from_acroform(pdf_path, config, widgets, dry_run)
        return

    try:
        pages = _load_snapshot(pdf_path)
    except FileNotFoundError as e:
        typer.echo(typer.style(f"  ERROR: {e}", fg=typer.colors.RED), err=True)
        raise typer.Exit(1) from None

    output = (pdf_path.parent / _OUTPUT_FILENAME).resolve()

    typer.echo(f"Form:    {config.get('form_name', config.get('form_slug', '?'))}")
    typer.echo(f"Pages:   {len(pages)}")
    typer.echo(f"Output:  {output}")

    all_entries: list[_Entry] = []
    for entry in pages:
        page_num: int = entry["page"]
        blocks: list[dict[str, Any]] = entry["response"]["Blocks"]
        page_entries, notes = _extract_page(page_num, blocks)
        typer.echo(f"  Page {page_num}: {len(page_entries)} entries")
        for note in notes:
            if note.startswith("WARN"):
                typer.echo(typer.style(f"    {note}", fg=typer.colors.YELLOW), err=True)
            else:
                typer.echo(f"    {note}")
        all_entries.extend(page_entries)

    path_counts = Counter(c.path for c in all_entries)
    for c in all_entries:
        if path_counts[c.path] > 1:
            c.generated = "conflict:duplicate"

    typer.echo(f"  Total: {len(all_entries)} entries")
    _write_yaml(output, config, all_entries, dry_run)
    if not dry_run:
        typer.echo(typer.style(f"Done -> {output}", fg=typer.colors.GREEN))


if __name__ == "__main__":
    app()
