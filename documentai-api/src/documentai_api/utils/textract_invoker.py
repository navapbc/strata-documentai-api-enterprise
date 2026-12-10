"""Call Textract and record the cost of each call on the document's estimatedCost map.

The Textract counterpart of invoke_and_track in utils/bedrock_invoker.py: one function per
Textract call, each with its billed operation fixed, so a call can't be recorded under the
wrong operation. Cost is recorded only after the call returns, so a failed call costs
nothing. A missing ddb_key skips tracking, for callers without a document record.
"""

from typing import Any

from documentai_api.constants.processing import PipelineStep, TextractOperation
from documentai_api.services.textract import (
    TextractLine,
    TextractWord,
    analyze_id,
    get_layout_ocr_blocks,
    get_words,
    get_words_and_lines,
    start_document_analysis,
)
from documentai_api.utils.service_cost import track_textract_cost


def invoke_analyze_id_and_track(
    image_bytes: bytes, *, ddb_key: str | None, pipeline_step: PipelineStep
) -> dict[str, Any]:
    """Call Textract AnalyzeID, then record its cost."""
    response = analyze_id(image_bytes)
    track_textract_cost(ddb_key, pipeline_step, TextractOperation.ANALYZE_ID)
    return response


def invoke_layout_ocr_and_track(
    image_bytes: bytes, *, ddb_key: str | None, pipeline_step: PipelineStep
) -> list[dict[str, Any]]:
    """Call Textract AnalyzeDocument (LAYOUT), then record its cost."""
    blocks = get_layout_ocr_blocks(image_bytes)
    track_textract_cost(ddb_key, pipeline_step, TextractOperation.ANALYZE_DOCUMENT_LAYOUT)
    return blocks


def invoke_words_and_lines_and_track(
    image_bytes: bytes, *, ddb_key: str | None, pipeline_step: PipelineStep
) -> tuple[list[TextractWord], list[TextractLine]]:
    """Call Textract DetectDocumentText for words and lines, then record its cost."""
    words_and_lines = get_words_and_lines(image_bytes)
    track_textract_cost(ddb_key, pipeline_step, TextractOperation.DETECT_DOCUMENT_TEXT)
    return words_and_lines


def invoke_words_and_track(
    image_bytes: bytes, *, ddb_key: str | None, pipeline_step: PipelineStep
) -> list[TextractWord]:
    """Call Textract DetectDocumentText for words, then record its cost."""
    words = get_words(image_bytes)
    track_textract_cost(ddb_key, pipeline_step, TextractOperation.DETECT_DOCUMENT_TEXT)
    return words


# StartDocumentAnalysis feature types used when a form doesn't list any (mirrors the service)
DEFAULT_FORM_FEATURE_TYPES = ["FORMS", "TABLES"]


def billed_form_operations(feature_types: list[str]) -> list[TextractOperation]:
    """Return the billed operations for an AnalyzeDocument feature set.

    Forms and Tables are billed per page each and add up. Layout is billed on its own
    only when neither is requested; alongside them it is free.
    """
    operations = []
    if "FORMS" in feature_types:
        operations.append(TextractOperation.ANALYZE_DOCUMENT_FORMS)
    if "TABLES" in feature_types:
        operations.append(TextractOperation.ANALYZE_DOCUMENT_TABLES)
    if not operations and "LAYOUT" in feature_types:
        operations.append(TextractOperation.ANALYZE_DOCUMENT_LAYOUT)
    return operations


def invoke_start_document_analysis_and_track(
    *,
    source_bucket: str,
    source_key: str,
    job_id: str,
    feature_types: list[str] | None,
    ddb_key: str | None,
    pipeline_step: PipelineStep,
    pages: int,
) -> str:
    """Start an async Textract document analysis job, then record its cost.

    Textract bills a job when it starts, so the cost is recorded here, not when the
    result is fetched; a job that later fails is still billed. The feature types are
    resolved once and used for both the call and the pricing.
    """
    features = feature_types or DEFAULT_FORM_FEATURE_TYPES
    textract_job_id = start_document_analysis(
        source_bucket=source_bucket,
        source_key=source_key,
        job_id=job_id,
        feature_types=features,
    )
    for operation in billed_form_operations(features):
        track_textract_cost(ddb_key, pipeline_step, operation, pages=pages)
    return textract_job_id
