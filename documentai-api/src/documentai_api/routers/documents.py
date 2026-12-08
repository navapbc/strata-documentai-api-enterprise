"""Document endpoints (upload, query, delete, search)."""

import asyncio
import json
import uuid
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)

from documentai_api.annotations import (
    AiConsentFlag,
    AuthUser,
    DocumentCategoryField,
    ExternalDocumentId,
    ExternalSystemId,
    TraceId,
    UploadSourceField,
)
from documentai_api.classifiers.api_response import build_v1_api_response
from documentai_api.classifiers.document_classification import classify_as_ai_consent_declined
from documentai_api.config.env import get_env_config
from documentai_api.constants.api import ApiVisualizationTag
from documentai_api.constants.defaults import SystemDefaults
from documentai_api.constants.processing import (
    DeletionType,
    ProcessStatus,
    UploadMethod,
)
from documentai_api.logging import get_logger
from documentai_api.models.document_record import DocumentRecord
from documentai_api.models.job_status import (
    DocumentSearchRequest,
    DocumentSearchResponse,
    JobStatusResponse,
    UploadAsyncResponse,
)
from documentai_api.pipeline.document_lifecycle import insert_minimal_ddb_record
from documentai_api.pipeline.jobs import poll_for_completion
from documentai_api.pipeline.uploads import dispatch_upload
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.utils.auth import get_user_context_from_api_key
from documentai_api.utils.jobs import JobStatus, get_job_status
from documentai_api.utils.tenant_access import validate_document_tenant_access
from documentai_api.utils.uploads import (
    ImageConversionError,
    generate_unique_filename,
    validate_upload,
)
from documentai_api.utils.write_limit import increment_and_check

logger = get_logger(__name__)

# Router-level dep enforces auth on every route even if a handler forgets to inject `auth`.
# FastAPI caches the call within a request, so the per-handler `Depends(get_user_context_from_api_key)` is free.
router = APIRouter(dependencies=[Depends(get_user_context_from_api_key)])


# =============================================================================
# Endpoints
# =============================================================================


class _UploadResult:
    """Result of upload_document: job_id + status/message."""

    __slots__ = ("job_id", "job_status", "message")

    def __init__(self, job_id: str, job_status: str, message: str) -> None:
        self.job_id = job_id
        self.job_status = job_status
        self.message = message


async def upload_document(
    response: Response,
    file: UploadFile,
    auth: AuthUser,
    category: DocumentCategoryField = None,
    trace_id: TraceId = None,
    external_document_id: ExternalDocumentId = None,
    external_system_id: ExternalSystemId = None,
    ai_consent_flag: AiConsentFlag = True,
    is_demo: bool = False,
    is_test_run: bool = False,
    is_compare: bool = False,
    upload_source: UploadSourceField = None,
) -> _UploadResult:
    """Shared upload logic. Returns an _UploadResult with job_id, status, and message."""
    if not trace_id:
        trace_id = str(uuid.uuid4())

    response.headers["X-Trace-ID"] = trace_id

    actual_content_type = await validate_upload(file)
    filename: str = file.filename  # type: ignore[assignment]

    if not is_demo and not is_test_run:
        await asyncio.to_thread(increment_and_check, auth.tenant_id)

    logger.info(
        "Processing document",
        extra={
            "upload_filename": filename,
            "category": category,
            "content_type": actual_content_type,
            "is_demo": is_demo,
        },
    )

    job_id = str(uuid.uuid4())
    unique_file_name = generate_unique_filename(filename, job_id)
    ddb_key = unique_file_name

    if is_demo:
        input_location = get_env_config().documentai_demo_input_location
    else:
        input_location = get_env_config().documentai_input_location

    dest_path = f"{input_location}/{auth.tenant_id}/{unique_file_name}"

    try:
        record = DocumentRecord(
            ddb_key=ddb_key,
            original_file_name=filename,
            job_id=job_id,
            system_document_id=job_id,
            category=category,
            trace_id=trace_id,
            content_type=actual_content_type,
            external_document_id=external_document_id,
            external_system_id=external_system_id,
            ai_consent_flag=ai_consent_flag,
            upload_method=UploadMethod.DIRECT,
            upload_source=upload_source,
            tenant_id=auth.tenant_id,
            api_key_name=auth.api_key_name,
            is_demo=is_demo,
            is_test_run=is_test_run,
            ttl_days=SystemDefaults.DEMO_DOCUMENT_TTL_DAYS
            if is_demo
            else SystemDefaults.TEST_RUN_DOCUMENT_TTL_DAYS
            if is_test_run
            else SystemDefaults.COMPARE_DOCUMENT_TTL_DAYS
            if is_compare
            else None,
            is_compare=is_compare,
        )
        await asyncio.to_thread(insert_minimal_ddb_record, record)
    except Exception:
        logger.exception("Failed to create tracking record")
        raise HTTPException(status_code=500, detail="Failed to create upload record") from None

    if ai_consent_flag is False:
        await asyncio.to_thread(classify_as_ai_consent_declined, object_key=ddb_key)
        return _UploadResult(
            job_id=job_id,
            job_status=ProcessStatus.AI_CONSENT_DECLINED.value,
            message="Document not processed - AI consent not provided",
        )

    try:
        await dispatch_upload(
            src_file=file.file,
            dest_path=dest_path,
            original_file_name=filename,
            content_type=actual_content_type,
            category=category,
            job_id=job_id,
            trace_id=trace_id,
            ddb_key=ddb_key,
            tenant_id=auth.tenant_id,
        )
    except ImageConversionError:
        return _UploadResult(
            job_id=job_id,
            job_status=ProcessStatus.CONVERSION_FAILED.value,
            message="Image conversion failed",
        )

    return _UploadResult(
        job_id=job_id,
        job_status=ProcessStatus.NOT_STARTED.value,
        message="Document uploaded successfully",
    )


@router.post(
    "/v1/documents",
    status_code=status.HTTP_202_ACCEPTED,
    tags=[ApiVisualizationTag.DOCUMENTS_UPLOAD],
)
async def create_document(
    response: Response,
    file: UploadFile,
    auth: AuthUser,
    category: DocumentCategoryField = None,
    trace_id: TraceId = None,
    external_document_id: ExternalDocumentId = None,
    external_system_id: ExternalSystemId = None,
    ai_consent_flag: AiConsentFlag = True,
    upload_source: UploadSourceField = None,
) -> UploadAsyncResponse:
    """Upload a document for processing (fire-and-forget)."""
    result = await upload_document(
        response,
        file,
        auth,
        category,
        trace_id,
        external_document_id,
        external_system_id,
        ai_consent_flag,
        upload_source=upload_source,
    )
    return UploadAsyncResponse(
        job_id=result.job_id,
        job_status=result.job_status,
        message=result.message,
    )


_APIGW_MAX_TIMEOUT_SECONDS = 25  # API Gateway HTTP API hard limit is 30s; leave 5s buffer


@router.post(
    "/v1/documents/wait",
    tags=[ApiVisualizationTag.DOCUMENTS_UPLOAD],
    deprecated=True,
)
async def create_document_wait(
    request: Request,
    response: Response,
    file: UploadFile,
    auth: AuthUser,
    category: DocumentCategoryField = None,
    trace_id: TraceId = None,
    external_document_id: ExternalDocumentId = None,
    external_system_id: ExternalSystemId = None,
    ai_consent_flag: AiConsentFlag = True,
    include_extracted_data: bool = False,
    include_bounding_box: bool = False,
    timeout: Annotated[int, Query(ge=1)] = _APIGW_MAX_TIMEOUT_SECONDS,
    upload_source: UploadSourceField = None,
) -> JobStatusResponse:
    """**Deprecated.** Upload a document and poll until processing completes or timeout.

    This endpoint is deprecated and will be removed in a future release.
    API Gateway HTTP API enforces a hard 30-second integration timeout; BDA extraction
    commonly takes 30-50 seconds, so this endpoint cannot reliably return a result before
    the gateway terminates the connection.

    Use `POST /v1/documents` instead and poll `GET /v1/documents/{job_id}` for the result.
    """
    if include_bounding_box:
        include_extracted_data = True
    result = await upload_document(
        response,
        file,
        auth,
        category,
        trace_id,
        external_document_id,
        external_system_id,
        ai_consent_flag,
        upload_source=upload_source,
    )
    # Terminal states (consent declined, conversion failed) - return immediately.
    if ProcessStatus.is_classified(result.job_status):
        return JobStatusResponse(
            job_id=result.job_id,
            job_status=result.job_status,
            message=result.message,
        )
    safe_timeout = min(timeout, _APIGW_MAX_TIMEOUT_SECONDS)
    return await poll_for_completion(
        result.job_id,
        safe_timeout,
        request=request,
        include_extracted_data=include_extracted_data,
        include_bounding_box=include_bounding_box,
    )


@router.get(
    "/v1/documents/{job_id}",
    tags=[ApiVisualizationTag.DOCUMENTS_QUERY],
)
async def get_document_results(
    job_id: uuid.UUID,
    response: Response,
    auth: AuthUser,
    include_extracted_data: bool = False,
    include_bounding_box: bool = False,
    trace_id: TraceId = None,
) -> JobStatusResponse:
    """Get processing results by job ID."""
    if include_bounding_box:
        include_extracted_data = True
    if not trace_id:
        trace_id = str(uuid.uuid4())
    response.headers["X-Trace-ID"] = trace_id

    try:
        job_status = await asyncio.to_thread(get_job_status, str(job_id))

        validate_document_tenant_access(job_status.ddb_record, auth.tenant_id, str(job_id))

        # SECURITY: This must return the same 404 as validate_document_tenant_access
        # to prevent job_id enumeration across tenants.
        if job_status.process_status == ProcessStatus.DELETED.value:
            raise HTTPException(status_code=404, detail=f"Job ID {job_id} not found")

        if not job_status.v1_response_json:
            current_status = job_status.process_status or ProcessStatus.NOT_STARTED.value

            return JobStatusResponse(
                job_id=str(job_id),
                job_status=current_status,
                message=ProcessStatus.pending_message(current_status),
            )

        if job_status.process_status and ProcessStatus.is_classified(job_status.process_status):
            response.headers["Cache-Control"] = "private, max-age=3600, immutable"

        if include_extracted_data:
            if not job_status.object_key or not job_status.process_status:
                raise HTTPException(status_code=500, detail=f"Incomplete record for job {job_id}")

            result = await asyncio.to_thread(
                build_v1_api_response,
                object_key=job_status.object_key,
                job_status=job_status.process_status,
                include_extracted_data=True,
                include_bounding_box=include_bounding_box,
            )
            return JobStatusResponse.from_v1(result)
        else:
            return JobStatusResponse.from_v1(json.loads(job_status.v1_response_json))

    except HTTPException:
        raise
    except Exception:
        logger.exception(
            "get_document_results failed", extra={"job_id": str(job_id), "trace_id": trace_id}
        )
        raise HTTPException(status_code=500, detail="Failed to retrieve results") from None


@router.delete(
    "/v1/documents/{job_id}",
    tags=[ApiVisualizationTag.DOCUMENTS_DELETE],
)
async def delete_document(
    job_id: uuid.UUID,
    auth: AuthUser,
    soft_delete: bool = True,
) -> Response:
    """Delete a document by job ID.

    soft_delete=True (default): retain the S3 files, mark the record DELETED
    (recoverable). soft_delete=False: purge the document's S3 copies (original
    upload, truncated copy, preprocessing original, and extraction output) and
    mark the record DELETED (hard delete). Build page images uploaded via the
    builds API are not covered; they are subject to the preprocessing bucket's
    S3 lifecycle rules.
    """
    from documentai_api.utils.uploads import purge_document_s3_artifacts

    job_status = await asyncio.to_thread(get_job_status, str(job_id))

    validate_document_tenant_access(job_status.ddb_record, auth.tenant_id, str(job_id))

    current_status = job_status.process_status
    if current_status == ProcessStatus.DELETED.value:
        raise HTTPException(status_code=404, detail=f"Job ID {job_id} not found")

    if not current_status or not ProcessStatus.is_classified(current_status):
        raise HTTPException(
            status_code=400, detail="Cannot delete a document that is still processing"
        )

    if not job_status.object_key:
        raise HTTPException(status_code=500, detail=f"Incomplete record for job {job_id}")

    # hard delete purges every S3 copy of the document; soft delete retains them.
    # The record's tenant was validated == auth.tenant_id above. If the purge
    # can't confirm every copy is gone, do NOT mark the record deleted: surface a
    # 500 so the caller knows the data still exists and can retry (the record
    # stays non-deleted, so a retry isn't blocked by the already-deleted 404).
    if not soft_delete:
        failures = await asyncio.to_thread(
            purge_document_s3_artifacts,
            object_key=job_status.object_key,
            tenant_id=auth.tenant_id,
        )
        if failures:
            logger.error(
                "Hard delete purge incomplete; record left intact",
                extra={"job_id": str(job_id), "failed_locations": failures},
            )
            raise HTTPException(
                status_code=500,
                detail=f"Failed to fully delete document (locations: {', '.join(failures)})",
            )

    # mark DDB record as deleted, recording soft vs hard
    from documentai_api.utils.ddb import mark_document_deleted

    await asyncio.to_thread(
        mark_document_deleted,
        object_key=job_status.object_key,
        deletion_type=DeletionType.SOFT if soft_delete else DeletionType.HARD,
    )

    return Response(status_code=204)


@router.post(
    "/v1/documents/search",
    tags=[ApiVisualizationTag.DOCUMENTS_QUERY],
)
async def search_documents(body: DocumentSearchRequest, auth: AuthUser) -> DocumentSearchResponse:
    """Search for multiple documents by job IDs."""
    if not body.job_ids:
        raise HTTPException(status_code=400, detail="job_ids must not be empty")
    if len(body.job_ids) > SystemDefaults.MAX_SEARCH_JOB_IDS:
        raise HTTPException(
            status_code=400,
            detail=f"Maximum of {SystemDefaults.MAX_SEARCH_JOB_IDS} job_ids per request",
        )

    results: list[JobStatusResponse] = []
    job_statuses = await asyncio.gather(
        *[asyncio.to_thread(get_job_status, job_id) for job_id in body.job_ids],
        return_exceptions=True,
    )

    for job_id, job_status in zip(body.job_ids, job_statuses, strict=True):
        try:
            if isinstance(job_status, BaseException):
                raise job_status

            if not isinstance(job_status, JobStatus):
                raise TypeError(f"job_status is not a valid JobStatus: {type(job_status).__name__}")

            if (
                not job_status.ddb_record
                or job_status.ddb_record.get(DocumentMetadata.TENANT_ID) != auth.tenant_id
            ):
                results.append(
                    JobStatusResponse(
                        job_id=job_id,
                        job_status="not_found",
                        message="Job ID not found",
                    )
                )
            elif not job_status.v1_response_json:
                current_status = job_status.process_status or ProcessStatus.NOT_STARTED.value

                results.append(
                    JobStatusResponse(
                        job_id=job_id,
                        job_status=current_status,
                        message=ProcessStatus.pending_message(current_status),
                    )
                )
            elif body.include_extracted_data:
                if not job_status.object_key or not job_status.process_status:
                    results.append(
                        JobStatusResponse(
                            job_id=job_id,
                            job_status="error",
                            message="Incomplete record",
                        )
                    )
                else:
                    result = await asyncio.to_thread(
                        build_v1_api_response,
                        object_key=job_status.object_key,
                        job_status=job_status.process_status,
                        include_extracted_data=True,
                    )
                    results.append(JobStatusResponse.from_v1(result))
            else:
                results.append(JobStatusResponse.from_v1(json.loads(job_status.v1_response_json)))
        except Exception:
            logger.exception("Error retrieving job in search", extra={"job_id": job_id})
            results.append(
                JobStatusResponse(
                    job_id=job_id,
                    job_status="error",
                    message="Failed to retrieve results",
                )
            )

    return DocumentSearchResponse(results=results)
