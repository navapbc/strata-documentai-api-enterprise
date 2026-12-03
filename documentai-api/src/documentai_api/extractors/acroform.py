"""AcroForm extractor for machine-filled PDFs."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from documentai_api.dtos.extraction import ExtractionResult
from documentai_api.forms.spec.registry import apply_revision
from documentai_api.forms.spec.types import FormDefinition
from documentai_api.logging import get_logger
from documentai_api.utils.acro import (
    WidgetBox,
    decode_acroform_value,
    read_acroform_fields,
    read_widget_boxes,
)
from documentai_api.utils.extraction_timing import get_elapsed_time_seconds
from documentai_api.utils.form_output import (
    InvalidKey,
    Levels,
    collapse_raw,
    confidence_scores,
    parse_path,
    raw_store,
)
from documentai_api.utils.normalizers import normalize_value

logger = get_logger(__name__)


def _pick_box(boxes: list[WidgetBox], field_obj: Any) -> WidgetBox | None:
    """The widget a field's value sits in: for a radio group, the one whose state is selected."""
    if len(boxes) == 1:
        return boxes[0]

    selected = str(getattr(field_obj, "value", "") or "").lstrip("/")
    for box in boxes:
        if selected and selected in box.states:
            return box
    # a text field repeated on several pages has no selected widget: its first one stands for it
    return boxes[0] if all(not box.states for box in boxes) else None


def _build_acroform_result(
    form: FormDefinition,
    acroform_fields: dict[str, Any],
    started_at: datetime,
    widget_boxes: dict[str, list[WidgetBox]] | None = None,
) -> ExtractionResult:
    """Map AcroForm fields to output using the direct acroform_fields mapping.

    Each entry in form.acroform_fields is:
      "PDF Field Name": "section.table.idx.field" (nested: "section.table.idx.child.idx.field"), or "section.field" for top-level
    The decoded value is written directly to that path with no further transformation.
    """
    raw: dict[str, dict[Levels, dict[str, str]]] = {}
    invalid: set[InvalidKey] = set()
    geometry: dict[str, dict[str, float | int]] = {}

    for pdf_name, schema_path in form.acroform_fields.items():
        field_obj = acroform_fields.get(pdf_name)
        if field_obj is None:
            continue

        value_map = form.acroform_values.get(schema_path)
        value = decode_acroform_value(field_obj, value_map)
        if not value:
            continue

        if value_map and pdf_name in value_map:
            # Named-button checkbox: the field name carries the answer, so an
            # unchecked button says nothing and a checked one yields its mapped value.
            if value != "true":
                continue
            value = value_map[pdf_name]
        value, fmt_valid = normalize_value(form.formats.get(schema_path), value)

        p = parse_path(schema_path)
        if not p:
            logger.warning(f"Invalid acroform_fields path {schema_path!r}")
            continue

        raw_store(raw, invalid, p, value, fmt_valid)

        box = _pick_box(widget_boxes.get(pdf_name, []), field_obj) if widget_boxes else None
        if box is not None:
            geometry[schema_path] = {
                "left": box.left,
                "top": box.top,
                "width": box.width,
                "height": box.height,
                "page": box.page,
            }

    sections, fields_flat = collapse_raw(raw, {}, form.repeating_tables)
    completed_at = datetime.now(UTC)
    body = json.dumps(
        {
            "source": "acroform",
            "form": form.form_id,
            "sections": sections,
            "geometry": {k: box for k, box in geometry.items() if k in fields_flat},
        }
    ).encode()

    return ExtractionResult(
        document_type=form.form_id,
        body=body,
        processing_started_at=started_at,
        processing_completed_at=completed_at,
        processing_duration_seconds=get_elapsed_time_seconds(started_at, completed_at),
        field_confidence_scores=confidence_scores(fields_flat, invalid),
        field_empty_list=[],
    )


def _resolve_acroform_revision(
    form: FormDefinition, acroform_fields: dict[str, Any]
) -> FormDefinition:
    """Pick the revision whose acroform_fields best match the PDF's field names."""
    pdf_names = set(acroform_fields)

    best_rev, best_hits = None, 0
    for rev in form.revisions:
        hits = sum(1 for name in rev.acroform_fields if name in pdf_names)
        if hits > best_hits:
            best_hits, best_rev = hits, rev

    if best_rev:
        logger.info(f"AcroForm revision matched: {best_rev.revision!r} ({best_hits} field hits)")
        return apply_revision(form, best_rev)
    return form


def extract_acroform(
    form: FormDefinition,
    file_bytes: bytes,
    started_at: datetime,
) -> ExtractionResult | None:
    """Extract from a machine-filled PDF using AcroForm fields.

    Returns ExtractionResult if AcroForm fields are present, None otherwise.
    """
    fields = read_acroform_fields(file_bytes)
    if not fields:
        return None
    resolved = _resolve_acroform_revision(form, fields)
    return _build_acroform_result(resolved, fields, started_at, read_widget_boxes(file_bytes))
