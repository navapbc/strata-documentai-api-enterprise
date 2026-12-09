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
