"""Tests for processors/forms.py, using a real extraction of the WH-380-E fixtures."""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from documentai_api.dtos.extraction import ExtractionResult
from documentai_api.dtos.processing import ProcessorResult
from documentai_api.extractors.flatform import match_form_output
from documentai_api.forms.spec.registry import apply_revision, get_form_definition
from documentai_api.generated.env_var_names_generated import EnvVarNames
from documentai_api.processors.forms import process_form_result

_FIXTURES = (
    Path(__file__).parents[1] / "helpers/fixtures/test-documents/standard-forms/wh-380-e/6-2020"
)


@pytest.fixture(scope="module")
def extraction() -> ExtractionResult:
    """The full-flat scan run through the extractor, as the result pipeline would produce it."""
    form = get_form_definition("wh-380-e")
    assert form is not None
    with gzip.open(_FIXTURES / "wh-380-e-6-2020-full-flat.textract.json.gz", "rb") as f:
        pages = json.loads(f.read())["pages"]
    blocks = [{**b, "Page": e["page"]} for e in pages for b in e["response"]["Blocks"]]
    return match_form_output(
        apply_revision(form, form.revisions[0]),
        blocks,
        datetime(2026, 12, 3, tzinfo=UTC),
        file_bytes=(_FIXTURES / "wh-380-e-6-2020-full-flat.pdf").read_bytes(),
    )


@pytest.fixture
def output_bucket(s3_bucket, monkeypatch):
    """The moto bucket, as the output location."""
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_OUTPUT_LOCATION, f"s3://{s3_bucket.name}/output")
    return s3_bucket


def test_process_form_result_writes_the_extraction_body(output_bucket, extraction):
    process_form_result("doc.pdf", extraction, "test-tenant-id")

    stored = output_bucket.Object("output/test-tenant-id/doc.pdf/textract/result.json")
    assert stored.content_type == "application/json"
    assert stored.get()["Body"].read() == extraction.body
    assert json.loads(extraction.body)["sections"]["section_i_employer"]["employer_name"]


def test_process_form_result_returns_the_processor_result(output_bucket, extraction):
    result = process_form_result(
        "doc.pdf", extraction, "test-tenant-id", "test-batch-id", "2026-12-03T00:00:00+00:00"
    )

    assert isinstance(result, ProcessorResult)
    assert result.object_key == "doc.pdf"
    assert result.tenant_id == "test-tenant-id"
    assert result.batch_id == "test-batch-id"
    assert result.result_processor_started_at == "2026-12-03T00:00:00+00:00"
    assert result.extraction_result is extraction
    assert result.output_uri == (
        f"s3://{output_bucket.name}/output/test-tenant-id/doc.pdf/textract/result.json"
    )


@pytest.mark.parametrize("body", [None, b""])
def test_process_form_result_raises_without_a_body_and_writes_nothing(output_bucket, body):
    with pytest.raises(ValueError, match="has no body"):
        process_form_result("doc.pdf", ExtractionResult(document_type="wh-380-e", body=body), "t")

    assert list(output_bucket.objects.all()) == []
