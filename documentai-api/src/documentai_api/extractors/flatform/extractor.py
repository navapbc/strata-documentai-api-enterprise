"""Textract standard form extractor.

Maps Textract KV, table, and radio output to a form schema defined in YAML.
Called by the result-processor Lambda once Textract output is available.

The extraction is a series of passes over one `Collector`, in this order:

  1. yes/no anchors      where each yes/no question is printed (checkboxes)
  2. KV                  textract labels -> values and anchors (labels)
  3. nearby              fields the KV pass left empty, from the nearest line (labels)
  4. tables              plain table columns (tables)
  5. table groups        repeated rows read from a table (tables)
  6. nested groups       a repeat inside each row of another (tables)
  7. named rows          fixed rows named by a printed label (tables)
  8. yes/no              Yes / No boxes; skips groups a table column already supplied (checkboxes)
  9. radios              marked options, by pixel density (radios)
 10. checkboxes          labelled checkboxes, by pixel density over Textract's status (checkboxes)

Later passes depend on earlier ones: the KV pass uses the yes/no anchors to place follow-up
fields, the nearby and radio passes use the KV anchors, and the yes/no pass reads
`collector.table_groups_done`, written by the table-group pass.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from opentelemetry import trace

from documentai_api.dtos.extraction import ExtractionResult
from documentai_api.extractors.flatform.checkboxes import (
    match_checkboxes,
    match_yes_no,
    yes_no_anchors,
)
from documentai_api.extractors.flatform.collector import Collector
from documentai_api.extractors.flatform.labels import (
    match_kv as match_kv_labels,
)
from documentai_api.extractors.flatform.labels import (
    match_nearby as match_nearby_labels,
)
from documentai_api.extractors.flatform.radios import match_radios
from documentai_api.extractors.flatform.tables import (
    match_named_rows,
    match_nested_table_groups,
    match_table_groups,
    match_tables,
)
from documentai_api.forms.spec.types import FormDefinition
from documentai_api.utils.extraction_timing import get_elapsed_time_seconds
from documentai_api.utils.form_output import (
    collapse_raw,
    confidence_scores,
    flat_key,
    make_is_repeating,
    prune_rows,
)
from documentai_api.utils.image import PageCache
from documentai_api.utils.textract_response_parser import Entry, TextractResponseParser

tracer = trace.get_tracer(__name__)


def _build_result(
    form: FormDefinition,
    collector: Collector,
    started_at: datetime,
    anchors: dict[str, Entry] | None = None,
    doc: TextractResponseParser | None = None,
) -> ExtractionResult:
    """Prune and collapse what the passes collected into the extraction result."""
    raw, invalid, nearby = prune_rows(
        collector.raw, collector.invalid, collector.nearby, collector.table_max_idx, form.row_keys
    )
    sections, fields_flat = collapse_raw(raw, collector.table_max_idx, form.repeating_tables)
    is_repeating = make_is_repeating(collector.table_max_idx, form.repeating_tables)
    nearby_keys = {flat_key(sec, lv, fld, is_repeating) for sec, lv, fld in nearby}
    completed_at = datetime.now(UTC)
    geometry: dict[str, dict[str, float | int]] = {}
    for k, v in (anchors or {}).items():
        if k not in fields_flat:
            continue
        if (
            v.value_left is not None
            and v.value_top is not None
            and v.value_width is not None
            and v.value_height is not None
        ):
            geometry[k] = {
                "left": v.value_left,
                "top": v.value_top,
                "width": v.value_width,
                "height": v.value_height,
                "page": v.page,
            }
        elif doc is not None and (placement := form.value_placements.get(k)) and fields_flat[k]:
            word = doc.find_value_word(fields_flat[k], v, placement)
            if word is not None:
                geometry[k] = {
                    "left": word.left,
                    "top": word.top,
                    "width": word.width,
                    "height": word.height,
                    "page": word.page,
                }
    # a mark's own box fills a gap Textract left, and is the only box a radio group has: the
    # question's value block says nothing about which option is marked
    for k, box in collector.geometry.items():
        if k in fields_flat and (k in form.radios or k not in geometry):
            geometry[k] = box
    body = json.dumps(
        {
            "source": "textract_standard_form",
            "form": form.form_id,
            "sections": sections,
            "geometry": geometry,
        }
    ).encode()

    return ExtractionResult(
        document_type=form.form_id,
        body=body,
        processing_started_at=started_at,
        processing_completed_at=completed_at,
        processing_duration_seconds=get_elapsed_time_seconds(started_at, completed_at),
        field_confidence_scores=confidence_scores(fields_flat, invalid, nearby_keys),
        field_empty_list=[k for k, v in fields_flat.items() if not v],
    )


def match_form_output(
    form: FormDefinition,
    textract_blocks: list[dict[str, Any]],
    started_at: datetime,
    file_bytes: bytes | None = None,
) -> ExtractionResult:
    """Map Textract KV output to schema using the revision's textract labels and radio options.

    `file_bytes` (the source PDF) is only needed to read radio circles by pixel density.
    """
    with tracer.start_as_current_span("form.parse_textract"):
        doc = TextractResponseParser(textract_blocks, file_bytes)
        collector = Collector(form)
        page_cache = PageCache(file_bytes) if file_bytes is not None else None

    with tracer.start_as_current_span("form.match_yes_no_anchors"):
        question_anchors = yes_no_anchors(form, doc)
    with tracer.start_as_current_span("form.match_kv_labels"):
        anchors = match_kv_labels(form, doc, collector, question_anchors)
    with tracer.start_as_current_span("form.match_nearby_labels"):
        match_nearby_labels(form, doc, anchors, collector)
    with tracer.start_as_current_span("form.match_tables"):
        match_tables(form, doc, collector)
    with tracer.start_as_current_span("form.match_table_groups"):
        match_table_groups(form, doc, collector)
    with tracer.start_as_current_span("form.match_nested_table_groups"):
        match_nested_table_groups(form, doc, collector)
    with tracer.start_as_current_span("form.match_named_rows"):
        match_named_rows(form, doc, collector)
    with tracer.start_as_current_span("form.match_yes_no"):
        match_yes_no(form, doc, collector, question_anchors)
    with tracer.start_as_current_span("form.match_radios"):
        match_radios(form, doc, anchors, collector, page_cache)
    with tracer.start_as_current_span("form.match_checkboxes"):
        match_checkboxes(form, doc, anchors, collector, page_cache)

    with tracer.start_as_current_span("form.build_result"):
        return _build_result(form, collector, started_at, anchors, doc)
