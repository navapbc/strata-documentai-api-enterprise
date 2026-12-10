"""Tests for pipeline/forms.py: the standard form dispatch and result pipelines.

The inputs are the WH-380-E fixtures (fillable PDF, flattened PDF, recorded Textract output);
S3, DDB and Textract are mocked.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import pytest

from documentai_api.dtos.processing import ProcessorResult
from documentai_api.forms.spec.registry import get_form_definition
from documentai_api.jobs.form_result_processor.main import _get_page_lines
from documentai_api.pipeline.forms import (
    run_standard_form_pipeline,
    run_standard_form_result_pipeline,
)
from documentai_api.schemas.document_metadata import DocumentMetadata

_MODULE = "documentai_api.pipeline.forms"
_FIXTURES = (
    Path(__file__).parents[1] / "helpers/fixtures/test-documents/standard-forms/wh-380-e/6-2020"
)
_STEM = "wh-380-e-6-2020-full"


def _form():
    form = get_form_definition("wh-380-e")
    assert form is not None
    return form


def _processor_result(result, ddb_key="doc.pdf"):
    return ProcessorResult(
        object_key=ddb_key,
        tenant_id="test-tenant-id",
        batch_id=None,
        extraction_result=result,
        output_uri="s3://out/test-tenant-id/doc.pdf/textract/result.json",
    )


def _blocks() -> list[dict[str, Any]]:
    with gzip.open(_FIXTURES / f"{_STEM}-flat.textract.json.gz", "rb") as f:
        pages = json.loads(f.read())["pages"]
    return [{**b, "Page": e["page"]} for e in pages for b in e["response"]["Blocks"]]


@pytest.fixture
def mock_set_extract_method(mocker):
    return mocker.patch(f"{_MODULE}.set_extract_method")


@pytest.fixture
def mock_process_form_result(mocker):
    return mocker.patch(
        f"{_MODULE}.process_form_result",
        side_effect=lambda ddb_key, result, *args, **kwargs: _processor_result(result),
    )


@pytest.fixture
def mock_classify(mocker):
    return mocker.patch(f"{_MODULE}.classify_extraction_result")


@pytest.fixture
def mock_start_analysis(mocker):
    # patched where the invoker calls it, so the cost tracking around it still runs
    return mocker.patch(
        "documentai_api.utils.textract_invoker.start_document_analysis",
        return_value="textract-test-job-id",
    )


@pytest.fixture
def mock_get_ddb_record(mocker):
    return mocker.patch(
        f"{_MODULE}.get_ddb_record", return_value={DocumentMetadata.JOB_ID: "test-job-id"}
    )


def _run(content_type: str, file_bytes: bytes) -> bool:
    return run_standard_form_pipeline(
        form=_form(),
        ddb_key="doc.pdf",
        content_type=content_type,
        file_bytes=file_bytes,
        tenant_id="test-tenant-id",
        source_bucket="bucket",
        source_key="input/test-tenant-id/doc.pdf",
        batch_id="test-batch-id",
    )


# =============================================================================
# run_standard_form_pipeline
# =============================================================================


def test_fillable_pdf_is_extracted_synchronously_without_textract(
    mock_set_extract_method, mock_process_form_result, mock_classify, mock_start_analysis
):
    pdf = (_FIXTURES / f"{_STEM}-fillable.pdf").read_bytes()

    assert _run("application/pdf", pdf) is True

    mock_start_analysis.assert_not_called()
    mock_set_extract_method.assert_called_once()
    mock_process_form_result.assert_called_once()
    classify = mock_classify.call_args.kwargs
    assert classify["ddb_key"] == "doc.pdf"
    assert classify["batch_id"] == "test-batch-id"
    assert classify["output_uri"] == "s3://out/test-tenant-id/doc.pdf/textract/result.json"
    assert json.loads(classify["result"].body)["sections"]  # the widget values were read


def test_flat_pdf_starts_an_async_textract_job_with_the_forms_features(
    mock_set_extract_method,
    mock_process_form_result,
    mock_classify,
    mock_start_analysis,
    mock_get_ddb_record,
):
    pdf = (_FIXTURES / f"{_STEM}-flat.pdf").read_bytes()

    assert _run("application/pdf", pdf) is False

    mock_start_analysis.assert_called_once_with(
        source_bucket="bucket",
        source_key="input/test-tenant-id/doc.pdf",
        job_id="test-job-id",
        feature_types=_form().form_textract_features,
    )
    mock_set_extract_method.assert_called_once()
    mock_process_form_result.assert_not_called()
    mock_classify.assert_not_called()


def test_flat_pdf_records_textract_cost_per_billed_feature_per_page(
    mocker, mock_set_extract_method, mock_start_analysis, mock_get_ddb_record
):
    """The async job is billed at start: one cost entry per billed feature, per page."""
    write = mocker.patch("documentai_api.utils.service_cost.write_service_cost")
    mock_get_ddb_record.return_value = {
        DocumentMetadata.JOB_ID: "test-job-id",
        DocumentMetadata.PAGES_DETECTED: 3,
    }
    pdf = (_FIXTURES / f"{_STEM}-flat.pdf").read_bytes()

    _run("application/pdf", pdf)

    recorded = {str(call.args[1]): call.args[2] for call in write.call_args_list}
    features = _form().form_textract_features
    expected = {
        cost_key: 3
        for feature, cost_key in (
            ("FORMS", "textract#extraction#analyzeDocumentForms#pages"),
            ("TABLES", "textract#extraction#analyzeDocumentTables#pages"),
        )
        if feature in features
    }
    assert expected  # the form requests at least one billed feature
    assert {k: v for k, v in recorded.items() if "analyzeDocument" in k} == expected


def test_acroform_path_records_no_textract_cost(
    mocker, mock_set_extract_method, mock_process_form_result, mock_classify, mock_start_analysis
):
    write = mocker.patch("documentai_api.utils.service_cost.write_service_cost")
    pdf = (_FIXTURES / f"{_STEM}-fillable.pdf").read_bytes()

    assert _run("application/pdf", pdf) is True

    mock_start_analysis.assert_not_called()
    write.assert_not_called()


def test_acroform_is_only_tried_for_pdfs(
    mock_set_extract_method, mock_classify, mock_start_analysis, mock_get_ddb_record
):
    """A fillable PDF's bytes under an image content type still go to Textract."""
    pdf = (_FIXTURES / f"{_STEM}-fillable.pdf").read_bytes()

    assert _run("image/jpeg", pdf) is False

    mock_start_analysis.assert_called_once()
    mock_classify.assert_not_called()


def test_missing_job_id_raises_before_starting_textract(
    mock_set_extract_method, mock_start_analysis, mock_get_ddb_record
):
    mock_get_ddb_record.return_value = {}
    pdf = (_FIXTURES / f"{_STEM}-flat.pdf").read_bytes()

    with pytest.raises(ValueError, match="No jobId"):
        _run("application/pdf", pdf)

    mock_start_analysis.assert_not_called()
    mock_set_extract_method.assert_not_called()


def test_missing_ddb_record_raises(mock_get_ddb_record):
    mock_get_ddb_record.return_value = None
    pdf = (_FIXTURES / f"{_STEM}-flat.pdf").read_bytes()

    with pytest.raises(ValueError, match="No jobId"):
        _run("application/pdf", pdf)


# =============================================================================
# run_standard_form_result_pipeline
# =============================================================================


def _run_result(blocks, page_lines, file_bytes=None):
    run_standard_form_result_pipeline(
        ddb_key="doc.pdf",
        form=_form(),
        textract_blocks=blocks,
        tenant_id="test-tenant-id",
        page_lines=page_lines,
        file_bytes=file_bytes,
        batch_id="test-batch-id",
        result_processor_started_at="2026-12-03T00:00:00+00:00",
    )


def test_result_pipeline_extracts_writes_and_classifies(mock_process_form_result, mock_classify):
    blocks = _blocks()
    pdf = (_FIXTURES / f"{_STEM}-flat.pdf").read_bytes()

    _run_result(blocks, _get_page_lines(blocks), pdf)

    process_args = mock_process_form_result.call_args.args
    assert process_args[0] == "doc.pdf"
    assert process_args[2:] == ("test-tenant-id", "test-batch-id", "2026-12-03T00:00:00+00:00")
    sections = json.loads(process_args[1].body)["sections"]
    assert sections["section_i_employer"]["employer_name"]

    classify = mock_classify.call_args.kwargs
    assert classify["ddb_key"] == "doc.pdf"
    assert classify["result"] is process_args[1]
    assert classify["output_uri"] == "s3://out/test-tenant-id/doc.pdf/textract/result.json"
    assert classify["result_processor_started_at"] == "2026-12-03T00:00:00+00:00"


def test_result_pipeline_raises_when_no_revision_matches_and_writes_nothing(
    mock_process_form_result, mock_classify
):
    blocks = _blocks()
    page_lines = [["Some other form", "No footer here"]]

    with pytest.raises(ValueError, match="No 'wh-380-e' revision matched") as exc:
        _run_result(blocks, page_lines)

    assert "searched (page 1)" in str(exc.value)
    mock_process_form_result.assert_not_called()
    mock_classify.assert_not_called()


def test_result_pipeline_error_names_the_form_without_page_text(mock_process_form_result):
    with pytest.raises(ValueError, match=r"No 'wh-380-e' revision matched for doc\.pdf"):
        _run_result([], [])

    mock_process_form_result.assert_not_called()
