"""Tests for utils/uploads.py helper functions."""

import asyncio
import io
import logging
import os
from datetime import UTC, datetime
from urllib.parse import quote, unquote_plus

import pytest
from fastapi import HTTPException, UploadFile
from freezegun import freeze_time
from starlette.datastructures import Headers

from documentai_api.constants.processing import ExtractMethod, S3MetadataKeys
from documentai_api.generated.env_var_names_generated import EnvVarNames
from documentai_api.utils.s3 import (
    extract_s3_info_from_event,
    get_bucket_and_key,
    write_extraction_output,
)
from documentai_api.utils.uploads import (
    _save_original_to_preprocessing,
    generate_unique_filename,
    move_presigned_to_input,
    purge_document_s3_artifacts,
    upload_document_for_processing,
    validate_file_type,
    validate_s3_object_is_bda_native,
    validate_upload,
)
from tests.helpers.documents import generate_ooxml_with_deep_entry
from tests.helpers.fixtures.paths import TEST_DOCS_DIR_HAPPY_PATH


def test_generate_unique_filename_simple():
    result = generate_unique_filename("report.pdf", "test-job-id")
    assert result == "report-test-job-id.pdf"


def test_generate_unique_filename_multi_dot():
    result = generate_unique_filename("report.v2.final.pdf", "test-job-id")
    assert result == "report.v2.final-test-job-id.pdf"


def test_generate_unique_filename_no_extension():
    result = generate_unique_filename("README", "test-job-id")
    assert result == "README-test-job-id"


def test_generate_unique_filename_empty_raises():
    with pytest.raises(ValueError, match="Invalid filename"):
        generate_unique_filename("", "test-job-id")


def test_generate_unique_filename_strips_path():
    result = generate_unique_filename("../../foo.pdf", "test-job-id")
    assert result == "foo-test-job-id.pdf"


def test_generate_unique_filename_non_ascii_replaced():
    # Non-ASCII characters (e.g. mangled em-dash) are replaced with underscores
    # so the S3 key round-trips cleanly through URL-encoding in event notifications.
    result = generate_unique_filename("Aug 3â\x80\x94Aug 16 - Infusion, Inc.pdf", "test-job-id")
    assert result.endswith("-test-job-id.pdf")
    assert result.isascii()


@pytest.mark.asyncio
async def test_validate_file_type_supported(runtime_required_env, blank_pdf_bytes):
    file = UploadFile(filename="test.pdf", file=io.BytesIO(blank_pdf_bytes))
    content_type = await validate_file_type(file)
    assert content_type == "application/pdf"


@pytest.mark.asyncio
async def test_validate_file_type_unsupported(runtime_required_env, empty_zip_bytes):
    file = UploadFile(filename="test.zip", file=io.BytesIO(empty_zip_bytes))
    with pytest.raises(HTTPException) as exc_info:
        await validate_file_type(file)
    assert exc_info.value.status_code == 400
    assert "Invalid file type" in exc_info.value.detail


@pytest.mark.asyncio
async def test_validate_file_type_docx_accepted(runtime_required_env, blank_docx_bytes):
    file = UploadFile(filename="test.docx", file=io.BytesIO(blank_docx_bytes))
    content_type = await validate_file_type(file)
    assert content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.mark.asyncio
async def test_validate_file_type_docx_deep_entry_accepted(runtime_required_env):
    """A docx whose word/ entry is past the header window is still detected (not zip)."""
    file = UploadFile(
        filename="deep.docx", file=io.BytesIO(generate_ooxml_with_deep_entry("word/document.xml"))
    )
    content_type = await validate_file_type(file)
    assert content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("member", "detected_subtype"),
    [
        ("xl/workbook.xml", "spreadsheetml.sheet"),
        ("ppt/presentation.xml", "presentationml.presentation"),
    ],
)
async def test_validate_file_type_xlsx_pptx_rejected_not_misdetected_as_docx(
    runtime_required_env, member, detected_subtype
):
    """xlsx/pptx resolve to their own subtype and are rejected - never treated as docx."""
    file = UploadFile(filename="deep.bin", file=io.BytesIO(generate_ooxml_with_deep_entry(member)))
    with pytest.raises(HTTPException) as exc_info:
        await validate_file_type(file)
    assert exc_info.value.status_code == 400
    # The *detected* type (quoted in the message) is the correct subtype, not docx.
    assert f"detected 'application/vnd.openxmlformats-officedocument.{detected_subtype}'" in (
        exc_info.value.detail
    )


@pytest.mark.asyncio
async def test_validate_file_type_password_protected_docx_accepted(runtime_required_env):
    """Encrypted (OLE2-wrapped) docx passes type validation instead of 400-ing as ms-excel.

    Acceptance is required so the async classifier can mark it PASSWORD_PROTECTED.
    """
    data = (TEST_DOCS_DIR_HAPPY_PATH / "synthetic-password-protected.docx").read_bytes()
    file = UploadFile(filename="pw.docx", file=io.BytesIO(data))
    content_type = await validate_file_type(file)
    assert content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.mark.asyncio
async def test_validate_file_type_odt_rejected_with_hint(runtime_required_env, blank_odt_bytes):
    file = UploadFile(filename="test.odt", file=io.BytesIO(blank_odt_bytes))
    with pytest.raises(HTTPException) as exc_info:
        await validate_file_type(file)
    assert exc_info.value.status_code == 400
    assert "aren't currently supported" in exc_info.value.detail
    assert ".docx" in exc_info.value.detail


@pytest.mark.asyncio
async def test_validate_file_type_doc_accepted(runtime_required_env, blank_doc_bytes):
    file = UploadFile(filename="test.doc", file=io.BytesIO(blank_doc_bytes))
    content_type = await validate_file_type(file)
    assert content_type == "application/msword"


@pytest.mark.asyncio
async def test_validate_file_type_resets_pointer(runtime_required_env, blank_pdf_bytes):
    """Verify the file pointer is reset after validation."""
    file = UploadFile(filename="test.pdf", file=io.BytesIO(blank_pdf_bytes))
    await validate_file_type(file)
    content = await file.read()
    assert len(content) == len(blank_pdf_bytes)


@pytest.mark.asyncio
async def test_validate_upload_missing_filename(runtime_required_env):
    file = UploadFile(filename="", file=io.BytesIO(b"fake"))
    with pytest.raises(HTTPException) as exc_info:
        await validate_upload(file)
    assert exc_info.value.status_code == 400
    assert "Filename is required" in exc_info.value.detail


@pytest.mark.asyncio
async def test_validate_upload_mime_mismatch_logs_warning(
    runtime_required_env, blank_pdf_bytes, caplog
):
    """Test that MIME mismatch between declared and detected types logs a warning."""
    file = UploadFile(
        filename="test.pdf",
        file=io.BytesIO(blank_pdf_bytes),
        headers=Headers({"content-type": "image/jpeg"}),
    )

    with caplog.at_level(logging.WARNING, logger="documentai_api.utils.uploads"):
        await validate_upload(file)

    assert "MIME mismatch" in caplog.text


def test_save_original_to_preprocessing_tenant_scoped(mocker, monkeypatch):
    """The upload-time original is stored under the tenant's preprocessing prefix."""
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_PREPROCESSING_LOCATION, "s3://bucket/preprocessing")
    mock_upload = mocker.patch("documentai_api.services.s3.upload_file")

    _save_original_to_preprocessing(
        b"data", "doc-uuid.png", "image/png", tenant_id="test-tenant-id"
    )

    assert mock_upload.call_args.args[0] == "bucket"
    assert mock_upload.call_args.args[1] == "preprocessing/test-tenant-id/doc-uuid.png"


def test_save_original_to_preprocessing_returns_write_time(mocker, monkeypatch):
    """The write time is returned so it can be carried to the processor as the clock start."""
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_PREPROCESSING_LOCATION, "s3://bucket/preprocessing")
    mocker.patch("documentai_api.services.s3.upload_file")

    with freeze_time("2026-01-01 12:00:00+00:00"):
        written_at = _save_original_to_preprocessing(b"data", "doc.png", "image/png", "tenant")

    assert datetime.fromisoformat(written_at) == datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def test_upload_document_for_processing_carries_preprocessing_write_time(mocker, monkeypatch):
    """The input object records when the original landed in preprocessing."""
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_PREPROCESSING_LOCATION, "s3://bucket/preprocessing")
    mocker.patch(
        "documentai_api.utils.uploads._save_original_to_preprocessing",
        return_value="2026-01-01T12:00:00+00:00",
    )
    mock_upload = mocker.patch("documentai_api.services.s3.upload_file")

    asyncio.run(
        upload_document_for_processing(
            src_file=io.BytesIO(b"data"),
            dest_path="s3://bucket/input/tenant/doc.png",
            original_file_name="doc.png",
            content_type="image/png",
            tenant_id="tenant",
            ddb_key=None,
        )
    )

    metadata = mock_upload.call_args.args[4]
    assert metadata[S3MetadataKeys.PREPROCESSING_WRITTEN_AT] == "2026-01-01T12:00:00+00:00"


def test_upload_document_for_processing_omits_write_time_when_dest_is_preprocessing(
    mocker, monkeypatch
):
    """With no separate preprocessing write there is nothing to carry."""
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_PREPROCESSING_LOCATION, "s3://bucket/preprocessing")
    mock_upload = mocker.patch("documentai_api.services.s3.upload_file")

    asyncio.run(
        upload_document_for_processing(
            src_file=io.BytesIO(b"data"),
            dest_path="s3://bucket/preprocessing/tenant/build-id-page-1.pdf",
            original_file_name="page.pdf",
            content_type="application/pdf",
            tenant_id="tenant",
            ddb_key=None,
        )
    )

    assert S3MetadataKeys.PREPROCESSING_WRITTEN_AT not in mock_upload.call_args.args[4]


def test_move_presigned_to_input_carries_the_clients_upload_time(mocker, monkeypatch):
    """Total time starts when the client's upload landed, not when conversion wrote the copy."""
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_INPUT_LOCATION, "s3://bucket/input")
    uploaded_at = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    mocker.patch(
        "documentai_api.services.s3.get_object",
        return_value={
            "Metadata": {"job-id": "job-1"},
            "ContentType": "image/png",
            "Body": io.BytesIO(b"png-bytes"),
            "LastModified": uploaded_at,
        },
    )
    mock_upload = mocker.patch("documentai_api.services.s3.upload_file")

    move_presigned_to_input("bucket", "preprocessing/tenant/presigned/doc.png", "tenant")

    metadata = mock_upload.call_args.args[4]
    assert metadata["job-id"] == "job-1"
    assert datetime.fromisoformat(metadata[S3MetadataKeys.PREPROCESSING_WRITTEN_AT]) == uploaded_at


def test_move_presigned_to_input_passes_the_document_key_for_ocr_cost(mocker, monkeypatch):
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_INPUT_LOCATION, "s3://bucket/input")
    mocker.patch(
        "documentai_api.services.s3.get_object",
        return_value={
            "Metadata": {},
            "ContentType": "application/pdf",
            "Body": io.BytesIO(b"%PDF-"),
            "LastModified": datetime(2026, 1, 1, tzinfo=UTC),
        },
    )
    mocker.patch("documentai_api.services.s3.upload_file")
    mock_convert = mocker.patch(
        "documentai_api.utils.uploads.convert_scanned_pdf", return_value=b"%PDF-"
    )

    move_presigned_to_input("bucket", "preprocessing/tenant/presigned/doc.pdf", "tenant")

    mock_convert.assert_called_once_with(b"%PDF-", "doc.pdf")


def test_upload_document_for_processing_passes_the_document_key_for_ocr_cost(mocker, monkeypatch):
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_PREPROCESSING_LOCATION, "s3://bucket/preprocessing")
    mocker.patch("documentai_api.utils.uploads._save_original_to_preprocessing")
    mocker.patch("documentai_api.services.s3.upload_file")
    mock_convert = mocker.patch(
        "documentai_api.utils.uploads.convert_scanned_pdf", return_value=b"data"
    )

    asyncio.run(
        upload_document_for_processing(
            src_file=io.BytesIO(b"data"),
            dest_path="s3://bucket/input/tenant/doc.pdf",
            original_file_name="doc.pdf",
            content_type="application/pdf",
            tenant_id="tenant",
            ddb_key="doc.pdf",
        )
    )

    mock_convert.assert_called_once_with(b"data", "doc.pdf")


def test_upload_document_for_processing_skips_preprocessing_save_when_dest_is_preprocessing(
    mocker, monkeypatch
):
    """No redundant write when dest is already preprocessing (build page case)."""
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_PREPROCESSING_LOCATION, "s3://bucket/preprocessing")
    mock_save = mocker.patch("documentai_api.utils.uploads._save_original_to_preprocessing")
    mocker.patch("documentai_api.services.s3.upload_file")

    asyncio.run(
        upload_document_for_processing(
            src_file=io.BytesIO(b"data"),
            dest_path="s3://bucket/preprocessing/tenant/build-id-page-1.pdf",
            original_file_name="page.pdf",
            content_type="application/pdf",
            tenant_id="tenant",
            ddb_key=None,
        )
    )

    mock_save.assert_not_called()


def test_upload_document_for_processing_saves_preprocessing_when_dest_is_input(mocker, monkeypatch):
    """Preprocessing backup is written when dest is input (normal upload / submit case)."""
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_PREPROCESSING_LOCATION, "s3://bucket/preprocessing")
    mock_save = mocker.patch("documentai_api.utils.uploads._save_original_to_preprocessing")
    mocker.patch("documentai_api.services.s3.upload_file")

    asyncio.run(
        upload_document_for_processing(
            src_file=io.BytesIO(b"data"),
            dest_path="s3://bucket/input/tenant/doc.pdf",
            original_file_name="doc.pdf",
            content_type="application/pdf",
            tenant_id="tenant",
            ddb_key=None,
        )
    )

    mock_save.assert_called_once()


def test_validate_s3_object_is_bda_native_accepts_pdf(s3_bucket, blank_pdf_bytes):
    """A genuine PDF object passes content sniffing."""
    s3_bucket.put_object(Key="input/doc.pdf", Body=blank_pdf_bytes, ContentType="application/pdf")

    assert validate_s3_object_is_bda_native(s3_bucket.name, "input/doc.pdf") == "application/pdf"


def test_validate_s3_object_is_bda_native_rejects_disguised_content(s3_bucket, empty_zip_bytes):
    """A non-document uploaded under a document content_type is rejected.

    Covers SEC-HIGH-05: S3's presigned POST policy only enforces the declared
    Content-Type, so the actual bytes must be re-sniffed after upload.
    """
    s3_bucket.put_object(Key="input/evil.pdf", Body=empty_zip_bytes, ContentType="application/pdf")

    with pytest.raises(ValueError, match="not a supported document type"):
        validate_s3_object_is_bda_native(s3_bucket.name, "input/evil.pdf")


def test_purge_document_s3_artifacts_output_is_tenant_scoped(mocker, monkeypatch):
    """Output prefix delete uses a single tenant-scoped prefix covering all extraction output.

    Regression: before this fix, step 3 built the prefix by hand and omitted
    tenant_id, so the delete_prefix call targeted the wrong path and left the
    tenant's actual output on S3.
    """
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_INPUT_LOCATION, "s3://bucket/input")
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_OUTPUT_LOCATION, "s3://bucket/output")
    mock_delete_prefix = mocker.patch("documentai_api.services.s3.delete_prefix")
    mocker.patch("documentai_api.services.s3.delete_object")

    purge_document_s3_artifacts("doc.pdf", "test-tenant-id")

    prefixes_deleted = [call.args[1] for call in mock_delete_prefix.call_args_list]
    assert prefixes_deleted == ["output/test-tenant-id/doc.pdf/"]
    # Old (broken) un-scoped prefix must not appear.
    assert "output/doc.pdf/" not in prefixes_deleted


def test_purge_bda_output_deletes_bda_invoker_output(s3_bucket, monkeypatch):
    """purge_document_s3_artifacts removes the object that invoke_bedrock_data_automation would write."""
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_INPUT_LOCATION, f"s3://{s3_bucket.name}/input")
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_OUTPUT_LOCATION, f"s3://{s3_bucket.name}/output")

    output_uri = f"s3://{s3_bucket.name}/output"
    _, key = get_bucket_and_key(
        output_uri, "test-tenant-id", f"doc.pdf/{ExtractMethod.BDA}/invocation-id/result.json"
    )
    s3_bucket.put_object(Key=key, Body=b"bda output")

    purge_document_s3_artifacts("doc.pdf", "test-tenant-id")

    remaining = [o.key for o in s3_bucket.objects.filter(Prefix="output/test-tenant-id/doc.pdf/")]
    assert remaining == []


def test_purge_textract_output_deletes_write_extraction_output(s3_bucket, monkeypatch):
    """purge_document_s3_artifacts removes the object that write_extraction_output writes."""
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_INPUT_LOCATION, f"s3://{s3_bucket.name}/input")
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_OUTPUT_LOCATION, f"s3://{s3_bucket.name}/output")

    write_extraction_output("test-tenant-id", "textract", "id.jpg", b"{}")

    purge_document_s3_artifacts("id.jpg", "test-tenant-id")

    remaining = [o.key for o in s3_bucket.objects.filter(Prefix="output/test-tenant-id/id.jpg/")]
    assert remaining == []


def test_generate_unique_filename_survives_s3_url_encoding_round_trip():
    """The generated key must survive S3's URL-encoding round-trip unchanged.

    S3 URL-encodes object keys in event notifications; the processor decodes them
    with unquote_plus. A non-ASCII key decodes to a different string, causing a
    DDB key mismatch and a duplicate row.
    """
    filename = "Aug 3, 2026\xe2\x80\x94Aug 16, 2026 - Local Infusion, Inc.pdf"
    key = generate_unique_filename(filename, "test-job-id")
    round_tripped = os.path.basename(unquote_plus(quote(key, safe="")))
    assert round_tripped == key


def test_generate_unique_filename_ddb_key_matches_after_s3_event_round_trip(s3_bucket):
    """The ddb_key derived from an S3 event must match the key written at upload time.

    Regression: filenames with non-ASCII characters (e.g. em-dash) produced a
    URL-encoded key in the S3 event that decoded to a different string, causing
    get_ddb_record to miss and upsert_initial_ddb_record to create a second row.
    """
    filename = "Aug 3, 2026\xe2\x80\x94Aug 16, 2026 - Local Infusion, Inc.pdf"
    job_id = "test-job-id"

    ddb_key = generate_unique_filename(filename, job_id)
    object_key = f"input/test-tenant-id/{ddb_key}"

    s3_bucket.put_object(Key=object_key, Body=b"%PDF-1.4", ContentType="application/pdf")

    # EventBridge S3 event URL-encodes the key the same way S3 does
    event = {
        "detail": {
            "object": {"key": quote(object_key, safe="")},
            "bucket": {"name": s3_bucket.name},
        }
    }

    returned_key, *_ = extract_s3_info_from_event(event)
    assert os.path.basename(returned_key) == ddb_key


@pytest.mark.asyncio
async def test_purge_removes_build_sourced_merged_pdf(s3_bucket, monkeypatch, blank_pdf_bytes):
    """Merged PDF from a build submit lands where purge_document_s3_artifacts looks.

    _submit_build calls upload_document_for_processing with tenant_id, writing
    the merged PDF to input/{tenant}/{unique_file_name}. This pins that the purge
    finds and removes it - the mocked tenant_id tests only prove the arg is passed.
    """
    tenant_id = "test-tenant-id"
    unique_file_name = "document-build-build-uuid-job-uuid.pdf"
    input_location = f"s3://{s3_bucket.name}/input"
    preprocessing_location = f"s3://{s3_bucket.name}/preprocessing"

    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_INPUT_LOCATION, input_location)
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_PREPROCESSING_LOCATION, preprocessing_location)

    await upload_document_for_processing(
        src_file=io.BytesIO(blank_pdf_bytes),
        dest_path=f"{input_location}/{tenant_id}/{unique_file_name}",
        original_file_name=unique_file_name,
        content_type="application/pdf",
        tenant_id=tenant_id,
        ddb_key=None,
    )

    failures = purge_document_s3_artifacts(unique_file_name, tenant_id)

    assert failures == []
    remaining = [o.key for o in s3_bucket.objects.all()]
    assert remaining == []


def test_purge_preprocessing_deletes_original(s3_bucket, monkeypatch):
    """purge_document_s3_artifacts removes the single object written by _save_original_to_preprocessing."""
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_INPUT_LOCATION, f"s3://{s3_bucket.name}/input")
    monkeypatch.setenv(
        EnvVarNames.DOCUMENTAI_PREPROCESSING_LOCATION, f"s3://{s3_bucket.name}/preprocessing"
    )

    s3_bucket.put_object(Key="preprocessing/test-tenant-id/doc.pdf", Body=b"%PDF")

    purge_document_s3_artifacts("doc.pdf", "test-tenant-id")

    remaining = [o.key for o in s3_bucket.objects.filter(Prefix="preprocessing/test-tenant-id/")]
    assert remaining == []


def test_purge_preprocessing_uses_delete_object(mocker, monkeypatch):
    """Preprocessing original is a single object deleted with delete_object, not delete_prefix."""
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_INPUT_LOCATION, "s3://bucket/input")
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_PREPROCESSING_LOCATION, "s3://bucket/preprocessing")
    mock_delete = mocker.patch("documentai_api.services.s3.delete_object")
    mocker.patch("documentai_api.services.s3.delete_prefix")

    purge_document_s3_artifacts("doc.pdf", "test-tenant-id")

    deleted = [c.args for c in mock_delete.mock_calls]
    assert ("bucket", "preprocessing/test-tenant-id/doc.pdf") in deleted


def test_purge_deletes_truncated_copy(s3_bucket, monkeypatch):
    """purge_document_s3_artifacts removes the _truncated copy written by bda_invoker."""
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_INPUT_LOCATION, f"s3://{s3_bucket.name}/input")

    s3_bucket.put_object(Key="input/test-tenant-id/doc.pdf", Body=b"%PDF")
    s3_bucket.put_object(Key="input/test-tenant-id/doc_truncated.pdf", Body=b"%PDF truncated")

    purge_document_s3_artifacts("doc.pdf", "test-tenant-id")

    remaining = [o.key for o in s3_bucket.objects.filter(Prefix="input/test-tenant-id/")]
    assert remaining == []


def test_purge_truncated_copy_missing_does_not_fail(s3_bucket, monkeypatch):
    """Missing truncated copy is not reported as a failure."""
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_INPUT_LOCATION, f"s3://{s3_bucket.name}/input")

    s3_bucket.put_object(Key="input/test-tenant-id/doc.pdf", Body=b"%PDF")

    failures = purge_document_s3_artifacts("doc.pdf", "test-tenant-id")

    assert failures == []
