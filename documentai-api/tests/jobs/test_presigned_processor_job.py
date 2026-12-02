"""Tests for jobs/presigned_processor/main.py."""

from typing import Any

import pytest

from documentai_api.constants.processing import ProcessStatus
from documentai_api.jobs.presigned_processor.main import main
from documentai_api.schemas.document_metadata import DocumentMetadata

_MODULE = "documentai_api.jobs.presigned_processor.main"

# Minimal magic bytes for format detection
JPEG_MAGIC = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01"
PDF_MAGIC = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"


@pytest.fixture(autouse=True)
def mock_env(runtime_required_env):
    pass


@pytest.fixture
def ddb_record(ddb_doc_metadata_table):
    ddb_doc_metadata_table.put_item(
        Item={
            "fileName": "test-file-name.jpg",
            "tenantId": "test-tenant-id",
            DocumentMetadata.PROCESS_STATUS: ProcessStatus.PENDING_UPLOAD,
        }
    )


@pytest.fixture
def preprocessing_jpeg(s3_bucket, ddb_record):
    return s3_bucket.put_object(
        Key="preprocessing/test-tenant-id/presigned/test-file-name.jpg",
        Body=JPEG_MAGIC,
        ContentType="image/jpeg",
        Metadata={
            "job-id": "test-job-id",
            "trace-id": "test-trace-id",
            "original-file-name": "test-file-name.jpg",
        },
    )


@pytest.fixture
def preprocessing_heic(s3_bucket, ddb_record):
    return s3_bucket.put_object(
        Key="preprocessing/test-tenant-id/presigned/test-file-name.jpg",
        Body=b"heic-placeholder",
        ContentType="image/heic",
        Metadata={
            "job-id": "test-job-id",
            "trace-id": "test-trace-id",
            "original-file-name": "test-file-name.heic",
        },
    )


def test_native_type_written_to_input(preprocessing_jpeg, s3_bucket):
    """A BDA-native file is passed through and written to input without conversion."""
    main(preprocessing_jpeg.key, preprocessing_jpeg.bucket_name)

    obj = s3_bucket.Object("input/test-tenant-id/test-file-name.jpg")
    response = obj.get()
    assert response["ContentType"] == "image/jpeg"
    assert response["Body"].read() == JPEG_MAGIC


def test_native_type_metadata_preserved(preprocessing_jpeg, s3_bucket):
    """S3 metadata is forwarded to the input object."""
    main(preprocessing_jpeg.key, preprocessing_jpeg.bucket_name)

    obj = s3_bucket.Object("input/test-tenant-id/test-file-name.jpg")
    metadata = obj.get()["Metadata"]
    assert metadata["job-id"] == "test-job-id"
    assert metadata["trace-id"] == "test-trace-id"


def test_requires_conversion_type_converted(preprocessing_heic, s3_bucket, mocker):
    """A REQUIRES_CONVERSION type is converted to PNG and written to input."""
    mock_convert = mocker.patch(
        "documentai_api.utils.uploads.convert_file",
        return_value=(b"converted-png-bytes", "image/png"),
    )

    main(preprocessing_heic.key, preprocessing_heic.bucket_name)

    mock_convert.assert_called_once_with(b"heic-placeholder", "image/heic")

    obj = s3_bucket.Object("input/test-tenant-id/test-file-name.jpg")
    response = obj.get()
    assert response["ContentType"] == "image/png"
    assert response["Body"].read() == b"converted-png-bytes"


def test_conversion_failure_calls_classify_as_failed(preprocessing_heic, mocker):
    """When conversion raises ValueError, the document is marked failed and no input write occurs."""
    mocker.patch(
        "documentai_api.utils.uploads.convert_file",
        side_effect=ValueError("unsupported format"),
    )
    mock_classify = mocker.patch(f"{_MODULE}.classify_as_failed")
    mock_upload = mocker.patch("documentai_api.utils.uploads.s3_service.upload_file")

    main(preprocessing_heic.key, preprocessing_heic.bucket_name)

    mock_classify.assert_called_once()
    assert mock_classify.call_args.kwargs["object_key"] == "test-file-name.jpg"
    mock_upload.assert_not_called()


def test_input_key_uses_tenant_id_from_ddb(preprocessing_jpeg, s3_bucket):
    """Input key is scoped to the tenant_id resolved from the DDB record."""
    main(preprocessing_jpeg.key, preprocessing_jpeg.bucket_name)

    # Should land under test-tenant-id prefix, not a bare key
    obj = s3_bucket.Object("input/test-tenant-id/test-file-name.jpg")
    obj.get()  # raises if key doesn't exist


def _put_orphan(s3_bucket: Any) -> str:
    s3_bucket.put_object(
        Key="preprocessing/unknown/presigned/orphan.pdf",
        Body=PDF_MAGIC,
        ContentType="application/pdf",
        Metadata={"job-id": "j1", "trace-id": "t1", "original-file-name": "orphan.pdf"},
    )
    return "preprocessing/unknown/presigned/orphan.pdf"


def test_missing_ddb_record_raises_and_writes_nothing(s3_bucket, mocker):
    """No DDB record: raise (so EventBridge retries / DLQ) rather than guess a tenant."""
    key = _put_orphan(s3_bucket)
    mocker.patch(f"{_MODULE}.get_ddb_record", return_value=None)
    mock_upload = mocker.patch("documentai_api.utils.uploads.s3_service.upload_file")

    with pytest.raises(ValueError, match="No DynamoDB record"):
        main(key, s3_bucket.name)

    mock_upload.assert_not_called()


def test_record_without_tenant_id_raises(s3_bucket, mocker):
    """A record with an empty tenantId must not produce an input// key."""
    key = _put_orphan(s3_bucket)
    mocker.patch(
        f"{_MODULE}.get_ddb_record",
        return_value={
            DocumentMetadata.TENANT_ID: "",
            DocumentMetadata.PROCESS_STATUS: ProcessStatus.PENDING_UPLOAD,
        },
    )
    mock_upload = mocker.patch("documentai_api.utils.uploads.s3_service.upload_file")

    with pytest.raises(ValueError, match="no tenantId"):
        main(key, s3_bucket.name)

    mock_upload.assert_not_called()


@pytest.mark.parametrize("status", [ProcessStatus.STARTED, ProcessStatus.FAILED])
def test_duplicate_event_skipped_when_already_past_pending(
    status, preprocessing_jpeg, ddb_doc_metadata_table, mocker
):
    """A duplicate event for a record that already moved on must not rewrite input."""
    ddb_doc_metadata_table.put_item(
        Item={
            "fileName": "test-file-name.jpg",
            "tenantId": "test-tenant-id",
            DocumentMetadata.PROCESS_STATUS: status,
        }
    )
    mock_upload = mocker.patch("documentai_api.utils.uploads.s3_service.upload_file")
    mock_classify = mocker.patch(f"{_MODULE}.classify_as_failed")

    main(preprocessing_jpeg.key, preprocessing_jpeg.bucket_name)

    mock_upload.assert_not_called()
    mock_classify.assert_not_called()


def test_unexpected_error_marks_document_failed(preprocessing_jpeg, mocker):
    """Non-conversion errors still give the client a terminal status instead of raising."""
    mocker.patch(
        "documentai_api.utils.uploads.s3_service.upload_file",
        side_effect=RuntimeError("S3 throttled"),
    )
    mock_classify = mocker.patch(f"{_MODULE}.classify_as_failed")

    main(preprocessing_jpeg.key, preprocessing_jpeg.bucket_name)

    mock_classify.assert_called_once()
    assert mock_classify.call_args.kwargs["object_key"] == "test-file-name.jpg"
    assert mock_classify.call_args.kwargs["error_message"] == "Presigned upload processing failed"
