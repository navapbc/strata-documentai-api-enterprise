"""Shared helpers used by single-file and batch upload endpoints."""

import asyncio
import os
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from io import BytesIO
from typing import Any, BinaryIO

import filetype  # type: ignore[import-untyped]
from fastapi import HTTPException, UploadFile
from opentelemetry import trace

from documentai_api.config.env import get_env_config
from documentai_api.constants.defaults import SystemDefaults
from documentai_api.constants.file_validation import FileValidation
from documentai_api.constants.processing import S3MetadataKeys
from documentai_api.logging import get_logger
from documentai_api.services import s3 as s3_service
from documentai_api.utils.document_categories import auto_register_category
from documentai_api.utils.file_conversion import convert_file, convert_scanned_pdf
from documentai_api.utils.s3 import (
    get_bucket_and_key,
    get_truncated_object_key,
    parse_s3_uri,
    sanitize_for_s3_key,
)

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)

# Simple magic-number formats (PDF, images, legacy Office) are identifiable from
# a small header; filetype needs only ~261 bytes and 4096 gives ample margin.
HEADER_PROBE_BYTES = 4096

# Office containers (OOXML / encrypted Office) can't be identified from a header
# (see FileValidation.is_office_container_magic), so they need the full file. Cap
# the read at one byte past the upload limit: enough to inspect any acceptable
# file, while an oversized file is truncated here and rejected by the size gate.
MAX_DETECT_BYTES = SystemDefaults.MAX_UPLOAD_SIZE_BYTES + 1


def _detect_ooxml_from_zip(data: bytes) -> str | None:
    """Identify an OOXML document by inspecting the real ZIP members.

    ``filetype`` only scans the first ~6KB of the archive for the word/, xl/ or
    ppt/ entry, so it mislabels documents whose identifying entry sits deeper as
    ``application/zip`` (common in newer Office builds with a larger
    ``[Content_Types].xml`` and more leading parts). Reading the central
    directory - which ``zipfile`` locates at the file tail - is independent of
    entry order and size. Returns None for a non-OOXML ZIP.
    """
    try:
        names = zipfile.ZipFile(BytesIO(data)).namelist()
    except zipfile.BadZipFile:
        return None
    return FileValidation.detect_ooxml_mime(names)


def _detect_mime(data: bytes) -> str:
    """Guess a MIME type from file bytes, defaulting to octet-stream.

    Office documents are containers rather than simple magic-number formats, so
    they are handled explicitly before falling back to ``filetype``:
      - ZIP-magic input is resolved to its OOXML subtype via the ZIP central
        directory (``filetype`` misses deep entries).
      - OLE2-magic input that is an encrypted OOXML package is reported as docx
        (the only supported OOXML subtype; the true subtype is unknowable
        without the password). Such files are short-circuited to
        PASSWORD_PROTECTED before any format-specific processing, so the guess
        is never acted on beyond passing type validation.
    """
    if data.startswith(FileValidation.ZIP_MAGIC):
        ooxml = _detect_ooxml_from_zip(data)
        if ooxml:
            return ooxml
    elif data.startswith(FileValidation.OLE2_MAGIC) and FileValidation.has_ooxml_encryption_markers(
        data
    ):
        return FileValidation.DOCX_MIME
    return filetype.guess_mime(data) or "application/octet-stream"


@dataclass
class _PurgeLocation:
    label: str
    location: str | None
    delete_fn: Callable[[str, str], Any]
    key: str | None = field(default=None)


class ImageConversionError(Exception):
    """Raised when image format conversion fails."""


def purge_document_s3_artifacts(object_key: str, tenant_id: str) -> list[str]:
    """Remove every S3 copy of a document, used by hard delete.

    Covers all locations a document's bytes can land:
       1. original upload (input)
       2. truncated copy written by bda_invoker for oversized docs (input)
       3. preprocessing original (single object written by _save_original_to_preprocessing)
       4. BDA output tree

    Attempts all locations regardless of individual failures (so one error doesn't
    strand the rest), and returns the names of any locations that could NOT be purged.

    The caller treats a non-empty return as a failed hard delete: an empty list
    means every artifact is confirmed gone. Note that S3 deletes are idempotent -
    a missing object is a success, not a failure - so a non-empty result reflects
    a real error (permissions, throttling, etc.), not "nothing to delete".
    """
    failures: list[str] = []
    env = get_env_config()

    locations = [
        _PurgeLocation("input", env.documentai_input_location, s3_service.delete_object),
        _PurgeLocation(
            "input_truncated",
            env.documentai_input_location,
            s3_service.delete_object,
            key=get_truncated_object_key(object_key),
        ),
        _PurgeLocation(
            "preprocessing", env.documentai_preprocessing_location, s3_service.delete_object
        ),
        _PurgeLocation(
            "output",
            env.documentai_output_location,
            lambda b, k: s3_service.delete_prefix(b, f"{k}/"),
        ),
    ]

    for pl in locations:
        if not pl.location:
            continue

        try:
            bucket, key = get_bucket_and_key(pl.location, tenant_id, pl.key or object_key)
            pl.delete_fn(bucket, key)
        except Exception as e:
            logger.warning(f"Failed to delete {pl.label} object for {object_key}: {e}")
            failures.append(pl.label)

    return failures


def generate_unique_filename(filename: str, job_id: str) -> str:
    """Generate a unique filename embedding the job_id."""
    if not filename:
        raise ValueError("Invalid filename")

    # Strip path components to prevent traversal or unintended S3 prefixes
    filename = sanitize_for_s3_key(filename)
    filename = os.path.basename(filename)
    name, ext = os.path.splitext(filename)

    return f"{name}-{job_id}{ext}"


async def validate_file_type(file: UploadFile) -> str:
    """Detect MIME type from file header bytes, verify it's supported, reset pointer.

    Returns the detected content type string.

    Raises:
        HTTPException 400: if the type isn't in FileValidation.SUPPORTED_CONTENT_TYPES.
    """
    data = await file.read(HEADER_PROBE_BYTES)
    if FileValidation.is_office_container_magic(data):
        # Container format: read the rest so OOXML / encryption detection can work.
        data += await file.read(MAX_DETECT_BYTES - len(data))
    actual_content_type = _detect_mime(data)
    await file.seek(0)

    if FileValidation.is_odt(actual_content_type):
        raise HTTPException(
            status_code=400,
            detail="OpenDocument Text (.odt) files aren't currently supported. "
            "Please save the document as PDF or Microsoft Word (.docx) and try again.",
        )

    if not FileValidation.is_supported(actual_content_type):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid file type detected '{actual_content_type}'"
                + (f" for '{file.filename}'" if file.filename else "")
                + f". File must be {', '.join(FileValidation.SUPPORTED_CONTENT_TYPES)}"
            ),
        )

    return actual_content_type


def validate_s3_object_is_bda_native(bucket: str, object_key: str) -> str:
    """Detect an S3 object's MIME type and reject non-BDA-native types.

    Probes the object header first; only Office containers (which OOXML detection
    must read in full - see _detect_mime) trigger a full-object fetch.

    Returns the detected content type.

    Raises:
        ValueError: if the detected type is not in FileValidation.NO_CONVERSION_NEEDED.
    """
    data = s3_service.get_object_header_bytes(bucket, object_key, HEADER_PROBE_BYTES)

    if FileValidation.is_office_container_magic(data):
        data = s3_service.get_file_bytes(bucket, object_key)

    detected = _detect_mime(data)

    if detected not in FileValidation.NO_CONVERSION_NEEDED:
        raise ValueError(
            f"Uploaded content is not a supported document type: detected '{detected}'. "
            f"Must be one of {', '.join(FileValidation.NO_CONVERSION_NEEDED)}."
        )

    return detected


async def validate_upload(file: UploadFile) -> str:
    """Full upload validation: filename, size, MIME detection, mismatch warning.

    Returns the detected content type string.

    Raises:
        HTTPException 400: if filename is missing, file too large, or type isn't supported.
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="Filename is required")

    # Size check: use Content-Length if available, otherwise probe the stream
    if file.size is not None:
        if file.size > SystemDefaults.MAX_UPLOAD_SIZE_BYTES:
            raise HTTPException(
                status_code=400,
                detail=f"File too large ({file.size} bytes). Maximum is {SystemDefaults.MAX_UPLOAD_SIZE_BYTES} bytes.",
            )
    else:
        # No Content-Length header - read one byte past the limit to detect oversized files
        probe = await file.read(SystemDefaults.MAX_UPLOAD_SIZE_BYTES + 1)
        if len(probe) > SystemDefaults.MAX_UPLOAD_SIZE_BYTES:
            raise HTTPException(
                status_code=400,
                detail=f"File too large. Maximum is {SystemDefaults.MAX_UPLOAD_SIZE_BYTES} bytes.",
            )
        await file.seek(0)

    actual_content_type = await validate_file_type(file)

    if file.content_type and file.content_type != actual_content_type:
        logger.warning(
            f"MIME mismatch: declared={file.content_type} detected={actual_content_type} file={file.filename}"
        )

    return actual_content_type


def _save_original_to_preprocessing(
    file_bytes: bytes, object_key: str, content_type: str, tenant_id: str
) -> str:
    """Save original file to preprocessing location for audit trail.

    Stored under the owning tenant's prefix (mirroring the input layout) so
    preprocessing artifacts are tenant-scoped. ``object_key`` is the bare
    filename; the tenant prefix is added here.

    Returns the ISO time of the write.

    Raises if DOCUMENTAI_PREPROCESSING_LOCATION is unset or the write fails -
    the upload must not proceed without a guaranteed original backup.
    """
    preprocessing_location = get_env_config().documentai_preprocessing_location
    if not preprocessing_location:
        raise RuntimeError(
            "DOCUMENTAI_PREPROCESSING_LOCATION is not set; refusing to upload without "
            "a preprocessing backup of the original"
        )

    bucket, key = get_bucket_and_key(preprocessing_location, tenant_id, object_key)
    # S3 stamps an object with when its write began, so take the time before uploading
    written_at = datetime.now(UTC).isoformat()
    s3_service.upload_file(bucket, key, BytesIO(file_bytes), content_type)
    logger.info(f"Original file saved to preprocessing: {key}")
    return written_at


def move_presigned_to_input(
    src_bucket: str,
    src_key: str,
    tenant_id: str,
) -> tuple[str, str]:
    """Read a presigned upload from preprocessing, convert if needed, write to input.

    Called by the presigned_processor Lambda after a file lands in preprocessing.
    Returns (final_content_type, input_s3_uri) for logging.
    """
    with tracer.start_as_current_span("presigned.read_original") as span:
        s3_response = s3_service.get_object(src_bucket, src_key)
        # carry when the client's upload landed in preprocessing, so total time includes conversion
        metadata: dict[str, str] = {
            **s3_response.get("Metadata", {}),
            S3MetadataKeys.PREPROCESSING_WRITTEN_AT: s3_response["LastModified"].isoformat(),
        }
        content_type: str = str(s3_response.get("ContentType", "application/octet-stream"))
        file_bytes: bytes = s3_response["Body"].read()
        span.set_attribute("document.size_bytes", len(file_bytes))

    if FileValidation.needs_conversion(content_type):
        try:
            file_bytes, content_type = convert_file(file_bytes, content_type)
        except ValueError as e:
            raise ImageConversionError(str(e)) from e

    if FileValidation.is_pdf_content_type(content_type):
        with tracer.start_as_current_span("presigned.convert_scanned_pdf"):
            file_bytes = convert_scanned_pdf(file_bytes, os.path.basename(src_key))

    filename = os.path.basename(src_key)
    input_location = get_env_config().input_location
    bucket, key = get_bucket_and_key(input_location, tenant_id, filename)
    with tracer.start_as_current_span("presigned.write_input") as span:
        span.set_attribute("document.size_bytes", len(file_bytes))
        s3_service.upload_file(bucket, key, BytesIO(file_bytes), content_type, metadata)
    logger.info(f"Presigned upload written to input: s3://{bucket}/{key}")
    return content_type, f"s3://{bucket}/{key}"


async def upload_document_for_processing(
    src_file: BinaryIO,
    dest_path: str,
    original_file_name: str,
    content_type: str,
    tenant_id: str,
    user_provided_document_category: str | None = None,
    job_id: str | None = None,
    trace_id: str | None = None,
    batch_id: str | None = None,
    build_id: str | None = None,
    *,
    ddb_key: str | None,
) -> None:
    """Upload a document file to S3 with traceability metadata.

    ddb_key is the document's DynamoDB key, used to record the cost of OCR on a scanned PDF.
    Callers without a document record (build page uploads) pass None, which skips the cost.

    Saves the original to preprocessing for audit unless the destination is
    already preprocessing (e.g. build pages written directly there).
    If the file requires format conversion (HEIC, WebP, GIF, BMP), a converted
    PNG is uploaded to the destination path; otherwise the original is uploaded.
    """
    bucket_name, object_key = parse_s3_uri(dest_path)

    file_bytes = await asyncio.to_thread(src_file.read)
    env = get_env_config()
    pre_bucket = env.preprocessing_bucket
    pre_prefix = env.preprocessing_prefix

    dest_is_preprocessing = (
        pre_bucket is not None
        and pre_prefix is not None
        and bucket_name == pre_bucket
        and (object_key == pre_prefix or object_key.startswith(pre_prefix + "/"))
    )

    # Skip if dest is already preprocessing - the main upload below is the write.
    preprocessing_written_at: str | None = None
    if not dest_is_preprocessing:
        preprocessing_written_at = _save_original_to_preprocessing(
            file_bytes, os.path.basename(object_key), content_type, tenant_id=tenant_id
        )

    if user_provided_document_category and tenant_id:
        try:
            await asyncio.to_thread(
                auto_register_category, tenant_id, user_provided_document_category
            )
        except Exception as e:
            logger.warning(
                f"Failed to auto-register category '{user_provided_document_category}' for tenant '{tenant_id}': {e}"
            )

    # handle format conversion for mobile/unsupported-by-BDA formats
    if FileValidation.needs_conversion(content_type):
        logger.info(
            f"Converting {content_type} to PNG",
            extra={"upload_filename": original_file_name, "original_size_bytes": len(file_bytes)},
        )

        try:
            converted_bytes, content_type = await asyncio.to_thread(
                convert_file, file_bytes, content_type
            )
        except ValueError as e:
            raise ImageConversionError(str(e)) from e

        src_file = BytesIO(converted_bytes)
    elif FileValidation.is_pdf_content_type(content_type):
        src_file = BytesIO(await asyncio.to_thread(convert_scanned_pdf, file_bytes, ddb_key))
    else:
        src_file = BytesIO(file_bytes)

    try:
        metadata = {}
        if user_provided_document_category:
            metadata[S3MetadataKeys.USER_PROVIDED_DOCUMENT_CATEGORY] = (
                user_provided_document_category
            )

        metadata[S3MetadataKeys.ORIGINAL_FILE_NAME] = original_file_name

        if preprocessing_written_at:
            metadata[S3MetadataKeys.PREPROCESSING_WRITTEN_AT] = preprocessing_written_at

        if job_id:
            metadata[S3MetadataKeys.JOB_ID] = job_id

        if trace_id:
            metadata[S3MetadataKeys.TRACE_ID] = trace_id

        if batch_id:
            metadata[S3MetadataKeys.BATCH_ID] = batch_id

        if build_id:
            metadata[S3MetadataKeys.BUILD_ID] = build_id

        logger.debug(
            "S3: Starting upload",
            extra={"metadata": metadata, "dest_path": dest_path},
        )

        s3_service.upload_file(bucket_name, object_key, src_file, content_type, metadata)
        logger.info("=== S3 UPLOAD SUCCESS ===")

    except Exception as e:
        logger.error(f"Error uploading file to S3: {e}")
        raise HTTPException(
            status_code=500,
            detail="Document upload failed",
        ) from e
