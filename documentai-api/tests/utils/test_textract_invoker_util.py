"""Tests for calling Textract with cost tracking."""

from unittest.mock import patch

import pytest

from documentai_api.constants.processing import PipelineStep
from documentai_api.utils import textract_invoker

WRITE = "documentai_api.utils.service_cost.write_service_cost"
SERVICE = "documentai_api.utils.textract_invoker"

# (invoker, service function it calls, expected estimatedCost key for reason=EXTRACTION)
CASES = [
    (
        textract_invoker.invoke_analyze_id_and_track,
        "analyze_id",
        "textract#extraction#analyzeId#pages",
    ),
    (
        textract_invoker.invoke_layout_ocr_and_track,
        "get_layout_ocr_blocks",
        "textract#extraction#analyzeDocumentLayout#pages",
    ),
    (
        textract_invoker.invoke_words_and_lines_and_track,
        "get_words_and_lines",
        "textract#extraction#detectDocumentText#pages",
    ),
    (
        textract_invoker.invoke_words_and_track,
        "get_words",
        "textract#extraction#detectDocumentText#pages",
    ),
]


@pytest.mark.parametrize(("invoke", "service_fn", "expected_key"), CASES)
def test_invoke_returns_result_and_records_cost(invoke, service_fn, expected_key):
    with patch(f"{SERVICE}.{service_fn}", return_value="RESULT") as call, patch(WRITE) as write:
        result = invoke(b"img", ddb_key="doc", pipeline_step=PipelineStep.EXTRACTION)

    assert result == "RESULT"
    call.assert_called_once_with(b"img")
    ddb_key, cost_key, pages = write.call_args.args
    assert ddb_key == "doc"
    assert str(cost_key) == expected_key
    assert pages == 1


@pytest.mark.parametrize(("invoke", "service_fn", "expected_key"), CASES)
def test_invoke_records_nothing_when_call_fails(invoke, service_fn, expected_key):
    with (
        patch(f"{SERVICE}.{service_fn}", side_effect=RuntimeError("textract down")),
        patch(WRITE) as write,
        pytest.raises(RuntimeError, match="textract down"),
    ):
        invoke(b"img", ddb_key="doc", pipeline_step=PipelineStep.EXTRACTION)

    write.assert_not_called()


@pytest.mark.parametrize(("invoke", "service_fn", "expected_key"), CASES)
def test_invoke_without_key_skips_tracking(invoke, service_fn, expected_key):
    with patch(f"{SERVICE}.{service_fn}", return_value="RESULT"), patch(WRITE) as write:
        result = invoke(b"img", ddb_key=None, pipeline_step=PipelineStep.EXTRACTION)

    assert result == "RESULT"
    write.assert_not_called()


def test_invoke_uses_caller_reason_in_key():
    with patch(f"{SERVICE}.get_words_and_lines", return_value=([], [])), patch(WRITE) as write:
        textract_invoker.invoke_words_and_lines_and_track(
            b"img", ddb_key="doc", pipeline_step=PipelineStep.PRECLASSIFICATION
        )
    assert str(write.call_args.args[1]) == "textract#preclassification#detectDocumentText#pages"
