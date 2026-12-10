"""Standard form pipeline: dispatch extractor, handle result, classify."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from opentelemetry import trace

from documentai_api.classifiers.document_classification import classify_extraction_result
from documentai_api.constants.file_validation import FileValidation
from documentai_api.constants.processing import ExtractMethod, PipelineStep
from documentai_api.extractors.acroform import extract_acroform
from documentai_api.extractors.flatform import match_form_output
from documentai_api.forms.spec.footer import SEARCH_LINES
from documentai_api.forms.spec.registry import (
    apply_revision,
    match_revision,
)
from documentai_api.forms.spec.types import FormDefinition
from documentai_api.logging import get_logger
from documentai_api.processors.forms import process_form_result
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.utils.ddb import get_ddb_record, set_extract_method
from documentai_api.utils.documents import get_page_count
from documentai_api.utils.textract_invoker import invoke_start_document_analysis_and_track

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)


def run_standard_form_pipeline(
    form: FormDefinition,
    ddb_key: str,
    content_type: str,
    file_bytes: bytes,
    tenant_id: str,
    source_bucket: str,
    source_key: str,
    batch_id: str | None = None,
) -> bool:
    """Run standard form extraction.

    Returns True if extraction completed synchronously (AcroForm path) and the
    document is fully classified.  Returns False if async Textract was started -
    the result-processor Lambda will finish the pipeline.
    """
    started_at = datetime.now(UTC)

    # Machine-filled PDF: try AcroForm first
    if content_type == FileValidation.PDF_MIME:
        result = extract_acroform(form, file_bytes, started_at)
        if result is not None:
            logger.info(f"AcroForm fields found for {form.form_id!r} for {ddb_key}")
            set_extract_method(ddb_key, ExtractMethod.TEXTRACT, started_at.isoformat())
            processor_result = process_form_result(ddb_key, result, tenant_id, batch_id)
            classify_extraction_result(
                ddb_key=ddb_key,
                result=result,
                output_uri=processor_result.output_uri,
                tenant_id=tenant_id,
                batch_id=batch_id,
                extraction_method=ExtractMethod.TEXTRACT,
            )
            return True

    # Async Textract path
    logger.info(f"Standard form {form.form_id!r}: starting async Textract for {ddb_key}")
    record = get_ddb_record(ddb_key)
    job_id = record.get(DocumentMetadata.JOB_ID) if record else None

    if not job_id:
        raise ValueError(f"No jobId found in DDB record for {ddb_key}")

    pages = (
        int((record or {}).get(DocumentMetadata.PAGES_DETECTED) or 0)
        or get_page_count(file_bytes)
        or 1
    )
    textract_job_id = invoke_start_document_analysis_and_track(
        source_bucket=source_bucket,
        source_key=source_key,
        job_id=job_id,
        feature_types=form.form_textract_features,
        ddb_key=ddb_key,
        pipeline_step=PipelineStep.EXTRACTION,
        pages=pages,
    )
    set_extract_method(ddb_key, ExtractMethod.TEXTRACT, started_at.isoformat())
    logger.info(f"Textract StartDocumentAnalysis started: JobId={textract_job_id} for {ddb_key}")
    return False


def run_standard_form_result_pipeline(
    ddb_key: str,
    form: FormDefinition,
    textract_blocks: list[dict[str, Any]],
    tenant_id: str,
    page_lines: list[list[str]],
    file_bytes: bytes | None = None,
    batch_id: str | None = None,
    result_processor_started_at: str | None = None,
) -> None:
    """Called by the result-processor Lambda once Textract output is available."""
    started_at = datetime.now(UTC)

    with tracer.start_as_current_span("form.match_revision"):
        rev = match_revision(form, page_lines)
    if rev is None:
        sample = ""
        if page_lines:
            first = page_lines[0]
            sample = f"; searched (page 1): first={first[:SEARCH_LINES]!r} last={first[-SEARCH_LINES:]!r}"
        raise ValueError(f"No {form.form_id!r} revision matched for {ddb_key}{sample}")

    with tracer.start_as_current_span("form.match_form_output"):
        result = match_form_output(
            apply_revision(form, rev), textract_blocks, started_at, file_bytes=file_bytes
        )

    with tracer.start_as_current_span("form.process_result"):
        processor_result = process_form_result(
            ddb_key, result, tenant_id, batch_id, result_processor_started_at
        )
    with tracer.start_as_current_span("form.classify"):
        classify_extraction_result(
            ddb_key=ddb_key,
            result=result,
            output_uri=processor_result.output_uri,
            tenant_id=tenant_id,
            batch_id=batch_id,
            extraction_method=ExtractMethod.TEXTRACT,
            result_processor_started_at=result_processor_started_at,
        )
