#!/usr/bin/env python3
"""Process Textract AnalyzeDocument output for standard forms."""

from __future__ import annotations

import json
from typing import Any

from opentelemetry import trace

from documentai_api.config.env import get_env_config
from documentai_api.constants.processing import ExtractMethod
from documentai_api.forms.spec.registry import get_form_definition
from documentai_api.logging import get_logger
from documentai_api.pipeline.forms import run_standard_form_result_pipeline
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.services import s3 as s3_service
from documentai_api.services.textract import get_document_analysis_blocks
from documentai_api.utils.ddb import get_ddb_record
from documentai_api.utils.s3 import get_bucket_and_key, write_extraction_output

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)


def _get_page_lines(blocks: list[dict[str, Any]]) -> list[list[str]]:
    """Return LINE texts grouped by page, each page sorted top-to-bottom."""
    line_blocks = [b for b in blocks if b.get("BlockType") == "LINE"]
    if not line_blocks:
        return []
    pages: dict[int, list[tuple[float, str]]] = {}
    for b in line_blocks:
        page = b.get("Page", 1)
        top = b.get("Geometry", {}).get("BoundingBox", {}).get("Top", 0.0)
        pages.setdefault(page, []).append((top, b.get("Text", "")))
    return [[text for _, text in sorted(lines)] for _, lines in sorted(pages.items())]


def main(
    job_id: str,
    ddb_key: str,
    result_processor_started_at: str | None = None,
) -> None:
    """Process a completed Textract form analysis job."""
    logger.info(f"Processing Textract form completion: job={job_id} ddb_key={ddb_key}")

    record = get_ddb_record(ddb_key)
    if not record:
        logger.error(f"No DDB record found for ddb_key: {ddb_key}")
        return

    tenant_id: str | None = record.get(DocumentMetadata.TENANT_ID)
    batch_id: str | None = record.get(DocumentMetadata.BATCH_ID)
    standard_form_id: str | None = record.get(
        DocumentMetadata.PRECLASSIFICATION_MATCHED_STANDARD_FORM_ID
    )

    if not tenant_id:
        logger.error(f"No tenant_id on DDB record for {ddb_key}")
        return

    form = get_form_definition(standard_form_id or "")
    if not form:
        logger.error(
            f"No form definition for standard_form_id {standard_form_id!r} (key={ddb_key})"
        )
        return

    with tracer.start_as_current_span("form.fetch_textract_blocks"):
        blocks = get_document_analysis_blocks(job_id)
    if not blocks:
        logger.error(f"No Textract blocks for job {job_id} ({ddb_key})")
        return

    try:
        write_extraction_output(
            tenant_id=tenant_id,
            extraction_method=ExtractMethod.TEXTRACT.value,
            file_name=ddb_key,
            body=json.dumps(blocks).encode(),
            content_type="application/json",
            output_file_name="blocks.json",
        )
        logger.info(f"Wrote raw Textract blocks for {ddb_key}")
    except Exception as e:
        logger.warning(f"Could not write raw Textract blocks: {e}")

    with tracer.start_as_current_span("form.page_lines"):
        page_lines = _get_page_lines(blocks)

    file_bytes: bytes | None = None
    try:
        input_bucket, input_key = get_bucket_and_key(
            get_env_config().input_location, tenant_id, ddb_key
        )
        file_bytes = s3_service.get_object(input_bucket, input_key)["Body"].read()
    except Exception as e:
        logger.warning(f"Could not fetch source file for checkbox check: {e}")

    run_standard_form_result_pipeline(
        ddb_key=ddb_key,
        form=form,
        textract_blocks=blocks,
        tenant_id=tenant_id,
        page_lines=page_lines,
        file_bytes=file_bytes,
        batch_id=batch_id,
        result_processor_started_at=result_processor_started_at,
    )
    logger.info(f"Form result pipeline complete for {ddb_key}")
