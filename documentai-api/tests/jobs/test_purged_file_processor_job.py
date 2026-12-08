"""Tests for jobs/purged_file_processor/main.py."""

from typing import Any, cast

import pytest

from documentai_api.jobs.purged_file_processor.main import (
    _file_name_from_input_key,
    _file_name_from_output_key,
    main,
)
from documentai_api.schemas.document_metadata import DocumentMetadata

EVENT_TIME = "2026-12-07T00:00:00Z"
INPUT_BUCKET = "input-bucket"
OUTPUT_BUCKET = "output-bucket"
_MODULE = "documentai_api.jobs.purged_file_processor.main"


@pytest.fixture(autouse=True)
def mock_env(runtime_required_env, mocker):
    mocker.patch(f"{_MODULE}._input_bucket_name", return_value=INPUT_BUCKET)
    mocker.patch(f"{_MODULE}._output_bucket_name", return_value=OUTPUT_BUCKET)


def _put_record(table: Any, file_name: str) -> None:
    table.put_item(Item={DocumentMetadata.FILE_NAME: file_name})


def _get_record(table: Any, file_name: str) -> dict[str, Any]:
    return cast(dict[str, Any], table.get_item(Key={DocumentMetadata.FILE_NAME: file_name})["Item"])


# =============================================================================
# Key parsing
# =============================================================================


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("input/test-tenant-1/test-file-1.pdf", "test-file-1.pdf"),
        ("input/test-tenant-2/test-file-2.jpg", "test-file-2.jpg"),
        ("input/demo/test-tenant-3/test-file-3.pdf", "test-file-3.pdf"),
    ],
)
def test_file_name_from_input_key(key, expected):
    assert _file_name_from_input_key(key) == expected


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("processed/test-tenant-1/test-file-1.pdf/bda/result.json", "test-file-1.pdf"),
        ("processed/test-tenant-2/test-file-2.jpg/textract/result.json", "test-file-2.jpg"),
        ("processed/test-tenant-3/test-file-3.pdf/job_metadata.json", "test-file-3.pdf"),
    ],
)
def test_file_name_from_output_key(key, expected):
    assert _file_name_from_output_key(key) == expected


def test_file_name_from_output_key_raises_on_short_key():
    with pytest.raises(ValueError, match="Unexpected output key"):
        _file_name_from_output_key("processed/test-tenant-1")


# =============================================================================
# Input bucket events
# =============================================================================


def test_input_purge_stamps_s3_input_purged_at(ddb_doc_metadata_table):
    _put_record(ddb_doc_metadata_table, "test-file-1.pdf")

    main("input/test-tenant-1/test-file-1.pdf", INPUT_BUCKET, EVENT_TIME)

    record = _get_record(ddb_doc_metadata_table, "test-file-1.pdf")
    assert record[DocumentMetadata.S3_INPUT_PURGED_AT] == EVENT_TIME


def test_input_purge_uses_event_time_not_now(ddb_doc_metadata_table):
    _put_record(ddb_doc_metadata_table, "test-file-1.pdf")

    main("input/test-tenant-1/test-file-1.pdf", INPUT_BUCKET, "2026-12-07T00:00:00Z")

    record = _get_record(ddb_doc_metadata_table, "test-file-1.pdf")
    assert record[DocumentMetadata.S3_INPUT_PURGED_AT] == "2026-12-07T00:00:00Z"


def test_input_purge_if_not_exists_keeps_first_time(ddb_doc_metadata_table):
    """A second purge event for the same file must not overwrite the first timestamp."""
    _put_record(ddb_doc_metadata_table, "test-file-1.pdf")

    main("input/test-tenant-1/test-file-1.pdf", INPUT_BUCKET, "2026-12-07T00:00:00Z")
    main("input/test-tenant-1/test-file-1.pdf", INPUT_BUCKET, "2026-12-08T00:00:00Z")

    record = _get_record(ddb_doc_metadata_table, "test-file-1.pdf")
    assert record[DocumentMetadata.S3_INPUT_PURGED_AT] == "2026-12-07T00:00:00Z"


# =============================================================================
# Output bucket events
# =============================================================================


def test_output_purge_stamps_s3_output_purged_at(ddb_doc_metadata_table):
    _put_record(ddb_doc_metadata_table, "test-file-1.pdf")

    main("processed/test-tenant-1/test-file-1.pdf/bda/result.json", OUTPUT_BUCKET, EVENT_TIME)

    record = _get_record(ddb_doc_metadata_table, "test-file-1.pdf")
    assert record[DocumentMetadata.S3_OUTPUT_PURGED_AT] == EVENT_TIME


def test_output_purge_if_not_exists_keeps_first_time(ddb_doc_metadata_table):
    """Multiple output objects expiring must not overwrite the first timestamp."""
    _put_record(ddb_doc_metadata_table, "test-file-1.pdf")

    main(
        "processed/test-tenant-1/test-file-1.pdf/bda/result.json",
        OUTPUT_BUCKET,
        "2026-12-07T00:00:00Z",
    )
    main(
        "processed/test-tenant-1/test-file-1.pdf/job_metadata.json",
        OUTPUT_BUCKET,
        "2026-12-08T00:00:00Z",
    )

    record = _get_record(ddb_doc_metadata_table, "test-file-1.pdf")
    assert record[DocumentMetadata.S3_OUTPUT_PURGED_AT] == "2026-12-07T00:00:00Z"


# =============================================================================
# Missing record (no-op paths)
# =============================================================================


def test_input_purge_no_op_when_record_missing(ddb_doc_metadata_table):
    """No record (TTL expired, truncated copy, etc.) must not create a stub."""
    main("input/test-tenant-1/ghost.pdf", INPUT_BUCKET, EVENT_TIME)

    response = ddb_doc_metadata_table.get_item(Key={DocumentMetadata.FILE_NAME: "ghost.pdf"})
    assert "Item" not in response


def test_output_purge_no_op_when_record_missing(ddb_doc_metadata_table):
    """ocr-mapping keys like processed/ocr-mapping/ocr/{key}.json resolve to 'ocr' - must not create a stub."""
    main("processed/ocr-mapping/ocr/some-key.json", OUTPUT_BUCKET, EVENT_TIME)

    response = ddb_doc_metadata_table.get_item(Key={DocumentMetadata.FILE_NAME: "ocr"})
    assert "Item" not in response


# =============================================================================
# Unknown bucket
# =============================================================================


def test_unknown_bucket_is_skipped(ddb_doc_metadata_table):
    _put_record(ddb_doc_metadata_table, "test-file-1.pdf")

    main("input/test-tenant-1/test-file-1.pdf", "some-other-bucket", EVENT_TIME)

    record = _get_record(ddb_doc_metadata_table, "test-file-1.pdf")
    assert DocumentMetadata.S3_INPUT_PURGED_AT not in record
    assert DocumentMetadata.S3_OUTPUT_PURGED_AT not in record
