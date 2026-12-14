"""BDA processor: tracing, DDB lookup, extraction dispatch. Returns ProcessorResult."""

from datetime import UTC, datetime
from typing import Any

from opentelemetry import trace
from opentelemetry.propagate import extract as otel_extract

from documentai_api.constants.defaults import ExtractionDefaults
from documentai_api.constants.processing import (
    BdaResponseFields,
    ProcessStatus,
)
from documentai_api.dtos.classification import ClassificationData
from documentai_api.dtos.processing import ProcessorResult
from documentai_api.extractors.bda import extract_bda_result
from documentai_api.logging import get_logger
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.utils.bda import (
    extract_bda_output_s3_uri,
    get_bda_result_json,
    get_ddb_record_from_bda_output,
    get_text_from_standard_blueprint,
)
from documentai_api.utils.extraction_timing import get_elapsed_time_seconds
from documentai_api.utils.service_cost import track_bda_cost

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)


def process_bda_result(
    bda_output_bucket_name: str,
    bda_output_object_key: str,
    result_processor_started_at: str | None = None,
) -> ProcessorResult:
    """Handle BDA S3 completion event. Returns ProcessorResult for pipeline classification."""
    bda_output_s3_uri = extract_bda_output_s3_uri(bda_output_bucket_name, bda_output_object_key)
    if not bda_output_s3_uri:
        raise ValueError("No BDA output S3 URI found")

    ddb_record = get_ddb_record_from_bda_output(bda_output_bucket_name, bda_output_object_key)
    if not ddb_record:
        raise ValueError(f"No DDB record found for BDA output: {bda_output_s3_uri}")

    carrier = {"traceparent": ddb_record.get(DocumentMetadata.TRACEPARENT, "")}
    ctx = otel_extract(carrier)

    with tracer.start_as_current_span("bda.result_process", context=ctx) as span:
        span.set_attribute("document.key", ddb_record.get(DocumentMetadata.FILE_NAME, ""))
        return _process_bda_result(bda_output_s3_uri, ddb_record, result_processor_started_at)


def _process_bda_result(
    bda_output_s3_uri: str,
    ddb_record: dict[str, Any],
    result_processor_started_at: str | None,
) -> ProcessorResult:
    file_name: str = ddb_record[DocumentMetadata.FILE_NAME]
    batch_id: str | None = ddb_record.get(DocumentMetadata.BATCH_ID)
    tenant_id: str | None = ddb_record.get(DocumentMetadata.TENANT_ID)

    bda_result_json = get_bda_result_json(bda_output_s3_uri)
    if not bda_result_json:
        raise ValueError("No BDA result JSON found")

    result, matched_blueprint = extract_bda_result(bda_result_json, bda_output_s3_uri)
    # BDA bills per page sent whether or not a blueprint matched; custom output costs more
    track_bda_cost(
        file_name,
        int(ddb_record.get(DocumentMetadata.PAGES_SENT_TO_BDA) or 0),
        is_custom=bool(matched_blueprint.name),
    )
    document_class = bda_result_json.get(BdaResponseFields.DOCUMENT_CLASS, {}).get(
        BdaResponseFields.DOCUMENT_TYPE
    )

    if result is not None:
        started_at_str = ddb_record.get(DocumentMetadata.EXTRACTION_STARTED_AT)

        if started_at_str:
            started = datetime.fromisoformat(started_at_str)
            completed = datetime.now(UTC)
            result.processing_started_at = started
            result.processing_completed_at = completed
            result.processing_duration_seconds = get_elapsed_time_seconds(started, completed)

        logger.info("Custom matching blueprint found, and document type matches. Success.")
        return ProcessorResult(
            object_key=file_name,
            tenant_id=tenant_id,
            batch_id=batch_id,
            result_processor_started_at=result_processor_started_at,
            extraction_result=result,
            output_uri=bda_output_s3_uri,
        )

    no_match_data = ClassificationData(
        bda_output_s3_uri=bda_output_s3_uri,
        matched_document_class=document_class,
        matched_blueprint_name=matched_blueprint.name,
        matched_blueprint_confidence=matched_blueprint.confidence,
    )

    text = get_text_from_standard_blueprint(bda_result_json)
    if text and len([c for c in text if c.isalnum()]) > int(
        ExtractionDefaults.BDA_DOCUMENT_DETECTION_MIN_CHAR_LENGTH
    ):
        msg = "No matching custom blueprint found. Document detected, but not implemented."
        logger.info(msg)
        return ProcessorResult(
            object_key=file_name,
            tenant_id=tenant_id,
            batch_id=batch_id,
            result_processor_started_at=result_processor_started_at,
            classification_data=ClassificationData(
                **{**no_match_data.__dict__, "additional_info": msg}
            ),
            status=ProcessStatus.NO_CUSTOM_BLUEPRINT_MATCHED,
        )

    msg = "No matching custom blueprint found. Unable to extract meaningful document content."
    logger.info(msg)
    return ProcessorResult(
        object_key=file_name,
        tenant_id=tenant_id,
        batch_id=batch_id,
        result_processor_started_at=result_processor_started_at,
        classification_data=ClassificationData(
            **{**no_match_data.__dict__, "additional_info": msg}
        ),
        status=ProcessStatus.NO_DOCUMENT_DETECTED,
    )
