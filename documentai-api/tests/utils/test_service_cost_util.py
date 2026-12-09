"""Tests for recording BDA/Textract page costs."""

from unittest.mock import patch

from documentai_api.constants.processing import (
    PipelineStep,
    ServiceCostService,
    ServiceCostSubReason,
    TextractOperation,
)
from documentai_api.dtos.llm_usage import LlmTokenKey
from documentai_api.dtos.service_cost import ServiceCostKey
from documentai_api.utils.service_cost import track_bda_cost, track_textract_cost

WRITE = "documentai_api.utils.service_cost.write_service_cost"


def test_service_cost_key_format_and_not_parsed_as_llm_key():
    key = ServiceCostKey(
        ServiceCostService.TEXTRACT,
        PipelineStep.PRECLASSIFICATION,
        ServiceCostSubReason.DETECT_DOCUMENT_TEXT,
    )
    assert str(key) == "textract#preclassification#detectDocumentText#pages"
    assert LlmTokenKey.parse(str(key)) is None


def test_track_textract_cost_writes_key_and_pages():
    with patch(WRITE) as write:
        track_textract_cost("doc", PipelineStep.EXTRACTION, TextractOperation.ANALYZE_ID)
    doc, key, pages = write.call_args.args
    assert doc == "doc"
    assert str(key) == "textract#extraction#analyzeId#pages"
    assert pages == 1


def test_track_textract_cost_scales_with_pages():
    with patch(WRITE) as write:
        track_textract_cost(
            "doc", PipelineStep.PRECLASSIFICATION, TextractOperation.DETECT_DOCUMENT_TEXT, pages=4
        )
    assert write.call_args.args[2] == 4


def test_track_bda_cost_custom_vs_standard():
    with patch(WRITE) as write:
        track_bda_cost("doc", pages=3, is_custom=True)
        track_bda_cost("doc", pages=3, is_custom=False)
    custom, standard = (c.args for c in write.call_args_list)
    assert str(custom[1]) == "bda#extraction#customOutput#pages"
    assert custom[2] == 3
    assert str(standard[1]) == "bda#extraction#standardOutput#pages"
    assert standard[2] == 3


def test_track_cost_skips_without_key_or_pages():
    with patch(WRITE) as write:
        track_textract_cost(None, PipelineStep.BLUR, TextractOperation.DETECT_DOCUMENT_TEXT)
        track_textract_cost("", PipelineStep.BLUR, TextractOperation.DETECT_DOCUMENT_TEXT)
        track_bda_cost("doc", pages=0, is_custom=True)
    write.assert_not_called()


def test_track_cost_failed_write_only_logs():
    with patch(WRITE, side_effect=RuntimeError("ddb down")):
        track_textract_cost("doc", PipelineStep.BLUR, TextractOperation.DETECT_DOCUMENT_TEXT)
        track_bda_cost("doc", pages=1, is_custom=True)  # must not raise
