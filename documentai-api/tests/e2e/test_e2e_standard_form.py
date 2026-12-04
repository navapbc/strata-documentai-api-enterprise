"""E2E tests for the standard form pipeline.

Uploads WH-380-E sample files via the API and waits for processing to complete,
asserting that preclassification correctly detects the standard form and
extracts structured data.

    uv run pytest tests/e2e/test_e2e_standard_form.py -v -s
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import boto3
import pytest
import requests

from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.services import ddb as ddb_service
from documentai_api.utils.s3 import parse_s3_uri

FIXTURES_DIR = Path(__file__).parent.parent / "helpers/fixtures/test-documents/standard-forms"


def _flatten_output(output: dict[str, Any]) -> dict[str, str]:
    """Flatten output sections to dot-path keys.

    Both AcroForm and Textract paths now produce:
      {"source": "acroform"|"textract_standard_form", "sections": {section: {field: value}}}

    Top-level field:       section.field
    Single table record:   section.table.field
    Repeated table record: section.table[i].field
    """
    result: dict[str, str] = {}
    for section_id, section_val in output.get("sections", {}).items():
        if not isinstance(section_val, dict):
            continue
        for field_id, field_val in section_val.items():
            if isinstance(field_val, dict):
                for sub_id, sub_val in field_val.items():
                    result[f"{section_id}.{field_id}.{sub_id}"] = sub_val
            elif isinstance(field_val, list):
                for i, record in enumerate(field_val):
                    if isinstance(record, dict):
                        for col_id, col_val in record.items():
                            result[f"{section_id}.{field_id}[{i}].{col_id}"] = col_val
            else:
                result[f"{section_id}.{field_id}"] = field_val
    return result


_WH_380_E = "wh-380-e/6-2020/wh-380-e-6-2020"
_WH_380_F = "wh-380-f/6-2020/wh-380-f-6-2020"

_CASES = [
    (f"{_WH_380_E}-full-fillable.pdf", "fillable"),
    (f"{_WH_380_E}-first-options-fillable.pdf", "fillable"),
    (f"{_WH_380_E}-last-options-fillable.pdf", "fillable"),
    (f"{_WH_380_E}-sparse-fillable.pdf", "fillable"),
    # the same filled forms with the fields flattened into the page, so they share the fillable
    # variants' expected.json
    (f"{_WH_380_E}-full-flat.pdf", "flat"),
    (f"{_WH_380_E}-first-options-flat.pdf", "flat"),
    (f"{_WH_380_E}-last-options-flat.pdf", "flat"),
    (f"{_WH_380_E}-sparse-flat.pdf", "flat"),
    (f"{_WH_380_E}-handwritten-flat.pdf", "flat"),
    (f"{_WH_380_F}-full-fillable.pdf", "fillable"),
    (f"{_WH_380_F}-first-options-fillable.pdf", "fillable"),
    (f"{_WH_380_F}-last-options-fillable.pdf", "fillable"),
    (f"{_WH_380_F}-sparse-fillable.pdf", "fillable"),
    # F's fillable cannot answer the two questions whose radio names are shared, so a flat variant
    # that answers them has its own `<name>-flat.expected.json`
    (f"{_WH_380_F}-full-flat.pdf", "flat"),
    (f"{_WH_380_F}-first-options-flat.pdf", "flat"),
    (f"{_WH_380_F}-last-options-flat.pdf", "flat"),
    (f"{_WH_380_F}-sparse-flat.pdf", "flat"),
    # image-only variants: scanned PDF exercises convert_scanned_pdf + text-match;
    # PNG exercises the OCR retry path in _get_blur_outcome
    (f"{_WH_380_F}-full-flat-image-only.pdf", "flat"),
    (f"{_WH_380_F}-full-flat-image-only-page1.png", "flat"),
]


# API Gateway rejects request bodies over 10 MB (413), so larger files go straight to S3.
_DIRECT_UPLOAD_MAX_BYTES = 9 * 1024 * 1024


def _upload(client: Callable[..., requests.Response], file_path: Path) -> str:
    """Upload a fixture and return its job id.

    Small files use POST /v1/documents. Larger ones use a presigned POST to S3, which
    bypasses the API Gateway size limit; processing starts from the S3 upload event.
    """
    if file_path.stat().st_size <= _DIRECT_UPLOAD_MAX_BYTES:
        with file_path.open("rb") as f:
            r = client("POST", "/v1/documents", expected_status=202, files={"file": f})
        return str(r.json()["jobId"])

    presigned = client(
        "POST",
        "/v1/documents/presigned-url",
        data={"filename": file_path.name, "content_type": "application/pdf"},
    ).json()
    with file_path.open("rb") as f:
        upload = requests.post(
            presigned["uploadUrl"],
            data=presigned["fields"],
            files={"file": (file_path.name, f, "application/pdf")},
            timeout=120,
        )
    detail = " ".join(re.findall(r"<(?:Code|Message)>(.*?)</", upload.text))
    assert upload.status_code in (200, 204), f"S3 upload failed: {upload.status_code} {detail}"
    return str(presigned["jobId"])


def _expected_path(filename: str) -> Path:
    """`<name>-fillable.pdf` / `<name>-flat.pdf` -> `<name>.expected.json`.

    A flat file uses `<name>-flat.expected.json` when there is one.
    """
    stem = re.sub(r"-(fillable|flat)\.pdf$", "", filename)
    if filename.endswith("-flat.pdf"):
        own = FIXTURES_DIR / f"{stem}-flat.expected.json"
        if own.exists():
            return own
    return FIXTURES_DIR / f"{stem}.expected.json"


@pytest.mark.flaky(reruns=0)
@pytest.mark.parametrize(("filename", "kind"), _CASES)
def test_standard_form_upload(filename, kind, client, e2e_tenant_id, reset_env):
    # intentionally using lazy imports to avoid pulling in AWS-dependent config
    # at collection time
    from documentai_api.config.env import get_env_config

    file_path = FIXTURES_DIR / filename
    if not file_path.exists():
        pytest.skip(f"Fixture not found: {file_path}")

    job_id = _upload(client, file_path)

    # flat files go through async Textract - give them more time
    timeout = 300 if kind == "flat" else 75

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client("GET", f"/v1/documents/{job_id}").json()
        if body.get("responseCode") is not None:
            break
        time.sleep(3)
    else:
        pytest.fail(f"{filename}: job {job_id} did not complete within {timeout}s")

    cfg = get_env_config()
    items = ddb_service.query_by_key(
        cfg.documentai_document_metadata_table_name or "",
        cfg.documentai_document_metadata_job_id_index_name or "",
        DocumentMetadata.JOB_ID,
        job_id,
    )
    assert items, f"Expected 1 DDB record for jobId {job_id}"
    assert len(items) == 1, f"Expected 1 DDB record for jobId {job_id}, got {len(items)}"
    record = items[0]

    print(f"\n{filename} ({kind}):")
    print(f"  responseCode={record.get(DocumentMetadata.RESPONSE_CODE)}")
    print(f"  extractionMethod={record.get(DocumentMetadata.EXTRACT_METHOD)}")
    print(f"  isStandardForm={record.get(DocumentMetadata.IS_STANDARD_FORM)}")
    print(f"  bdaOutputS3Uri={record.get(DocumentMetadata.BDA_OUTPUT_S3_URI)}")

    assert record.get(DocumentMetadata.IS_STANDARD_FORM) is True, (
        f"{filename}: expected isStandardForm=True in DDB record"
    )
    assert record.get(DocumentMetadata.EXTRACT_METHOD) == "textract", (
        f"{filename}: expected extractionMethod=textract"
    )
    assert record.get(DocumentMetadata.BDA_OUTPUT_S3_URI) is not None, (
        f"{filename}: expected output S3 URI to be written"
    )
    assert record.get(DocumentMetadata.RESPONSE_CODE) is not None, (
        f"{filename}: expected a responseCode"
    )

    # Assert the output body contains structured form data
    output_uri = record.get(DocumentMetadata.BDA_OUTPUT_S3_URI)
    assert output_uri is not None
    bucket, key = parse_s3_uri(output_uri)
    obj = boto3.client("s3").get_object(Bucket=bucket, Key=key)
    output = json.loads(obj["Body"].read())
    sections = output.get("sections", {})
    print(f"  output form={output.get('form')}, sections={list(sections.keys())}")
    assert output.get("form") == filename.split("/")[0]
    assert len(sections) > 0, "Expected at least one section extracted"

    expected_path = _expected_path(filename)
    if expected_path.exists():
        expected = json.loads(expected_path.read_text())
        fields_flat = _flatten_output(output)
        mismatches = []
        for dot_path, expected_val in expected.items():
            if dot_path.startswith("//"):
                continue
            actual_val = fields_flat.get(dot_path)
            # a list is a set of acceptable values (e.g. what is written and what OCR reads)
            acceptable = expected_val if isinstance(expected_val, list) else [expected_val]
            if actual_val not in acceptable:
                mismatches.append(f"  {dot_path}: expected={expected_val!r}, actual={actual_val!r}")
        assert not mismatches, f"{filename} field mismatches:\n" + "\n".join(mismatches)
