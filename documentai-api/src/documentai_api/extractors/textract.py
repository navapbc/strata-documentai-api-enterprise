"""Textract extractor: AnalyzeID extraction into an ExtractionResult."""

import json
from datetime import UTC, datetime

from opentelemetry import trace

from documentai_api.constants.file_validation import TextractConfig
from documentai_api.constants.processing import ExtractMethod, PipelineStep
from documentai_api.dtos.extraction import ExtractionResult
from documentai_api.logging import get_logger
from documentai_api.mappings import get_bda_field_map, get_document_class
from documentai_api.mappings.textract import get_supplemental_config
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.utils.ddb import get_ddb_record, set_extract_method
from documentai_api.utils.extraction_timing import get_elapsed_time_seconds
from documentai_api.utils.ssm import is_textract_identity_enabled
from documentai_api.utils.textract import (
    extract_fields_from_analyze_id,
    extract_supplemental_fields,
    get_id_type,
)
from documentai_api.utils.textract_invoker import invoke_analyze_id_and_track

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)


def extract_textract_identity(
    content_type: str,
    file_bytes: bytes,
    ddb_key: str,
) -> ExtractionResult | None:
    """Attempt Textract AnalyzeID extraction.

    Returns an ExtractionResult on success, or None if Textract should not be used
    (flag off, unsupported content type, or Textract failure).
    On failure, logs a warning and returns None so the caller falls through to BDA.
    """
    if not is_textract_identity_enabled():
        return None

    if content_type not in TextractConfig.SUPPORTED_CONTENT_TYPES:
        return None

    try:
        ddb_record = get_ddb_record(ddb_key) or {}
        started_at_str = ddb_record.get(DocumentMetadata.EXTRACTION_STARTED_AT)
        extract_started_at = (
            datetime.fromisoformat(started_at_str) if started_at_str else datetime.now(UTC)
        )

        with tracer.start_as_current_span("textract.analyze_id") as span:
            span.set_attribute("document.content_type", content_type)
            span.set_attribute("document.key", ddb_key)
            textract_response = invoke_analyze_id_and_track(
                file_bytes, ddb_key=ddb_key, pipeline_step=PipelineStep.EXTRACTION
            )
        extract_completed_at = datetime.now(UTC)
    except Exception as e:
        logger.warning(f"Textract AnalyzeID failed for {ddb_key}, falling back to BDA: {e}")
        return None

    id_type = get_id_type(textract_response)
    matched_document_class = get_document_class(id_type)
    field_map = get_bda_field_map(matched_document_class) if matched_document_class else {}
    fields = extract_fields_from_analyze_id(textract_response, field_map)

    if not matched_document_class or not fields:
        logger.info(
            f"Textract could not map document for {ddb_key} "
            f"(id_type={id_type}, class={matched_document_class}, fields={len(fields)}), "
            f"falling back to BDA"
        )
        return None

    supplemental_config = (
        get_supplemental_config(matched_document_class) if matched_document_class else None
    )

    if supplemental_config:
        all_blocks = []

        for doc in textract_response.get("IdentityDocuments", []):
            all_blocks.extend(doc.get("Blocks", []))

        if all_blocks:
            try:
                with tracer.start_as_current_span("bedrock.supplemental_extraction") as span:
                    span.set_attribute("document.key", ddb_key)
                    supplemental = extract_supplemental_fields(
                        all_blocks, *supplemental_config, ddb_key=ddb_key
                    )
                fields.update(supplemental)
            except Exception as e:
                logger.warning(
                    f"Supplemental Nova extraction failed for {ddb_key}, continuing without supplemental fields: {e}"
                )

    set_extract_method(ddb_key, ExtractMethod.TEXTRACT, extract_started_at.isoformat())

    field_confidence_scores = [{name: data["confidence"]} for name, data in fields.items()]
    field_empty_list = [name for name, data in fields.items() if not data.get("value")]
    extract_duration_seconds = get_elapsed_time_seconds(extract_started_at, extract_completed_at)

    logger.info(
        f"Textract identified document as {matched_document_class} "
        f"with {len(field_confidence_scores)} fields in {extract_duration_seconds}s"
    )

    body = json.dumps({"source": "textract", "fields": fields}).encode()

    return ExtractionResult(
        document_type=matched_document_class,
        body=body,
        processing_started_at=extract_started_at,
        processing_completed_at=extract_completed_at,
        processing_duration_seconds=extract_duration_seconds,
        field_confidence_scores=field_confidence_scores,
        field_empty_list=field_empty_list,
    )
