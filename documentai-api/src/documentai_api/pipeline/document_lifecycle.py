"""Document lifecycle: initial record creation and pre-extraction pipeline."""

import random
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal

from botocore.exceptions import ClientError
from opentelemetry import trace
from opentelemetry.propagate import inject

import documentai_api.utils.documents as document_utils
from documentai_api.classifiers.api_response import finalize_v1_response
from documentai_api.config.env import get_env_config
from documentai_api.constants.defaults import PreClassificationDefaults, UploadLimits
from documentai_api.constants.file_validation import FileValidation
from documentai_api.constants.processing import PipelineStep, ProcessStatus
from documentai_api.dtos.classification import PreclassificationMatchResult
from documentai_api.dtos.ddb import InitialDdbRecord, PreClassificationDdbFields, UpdateDdbRecord
from documentai_api.dtos.processing import InternalApiResponse, PreExtractionResult
from documentai_api.forms.spec.registry import get_form_definition
from documentai_api.logging import get_logger
from documentai_api.models.document_record import DocumentRecord
from documentai_api.schemas.tenants import TenantRecord
from documentai_api.services import cloudwatch as cloudwatch_service
from documentai_api.services import ddb as ddb_service
from documentai_api.services import s3 as s3_service
from documentai_api.services.textract import TextractLine, TextractWord
from documentai_api.utils.bbox_detection import BboxResult
from documentai_api.utils.blur_detection import BlurResult, detect_blur
from documentai_api.utils.ddb import update_ddb, upsert_ddb
from documentai_api.utils.document_categories import get_processing_percentage
from documentai_api.utils.evaluations import BlurSkipReason
from documentai_api.utils.image_optimization import get_bbox_if_enabled
from documentai_api.utils.otel_context import submit_with_otel_context
from documentai_api.utils.pdf import compress_pdf_for_classification, truncate_pdf_to_pages
from documentai_api.utils.preclassification import (
    find_matching_blueprint,
    preclassify_document,
    try_text_match_standard_form,
)
from documentai_api.utils.response_builder import get_internal_api_response
from documentai_api.utils.response_codes import ResponseCodes
from documentai_api.utils.ssm import (
    is_blur_detection_enabled,
    is_blur_rejection_enforced,
    is_multipage_document_flagging_enabled,
)
from documentai_api.utils.tenants import get_tenant
from documentai_api.utils.textract_invoker import invoke_words_and_lines_and_track

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)


def _detect_standard_form(
    category: str | None,
    blueprint_match_category: str | None = None,
) -> tuple[bool, str | None]:
    """Return (is_standard_form, matched_form_id).

    The classifier's blueprint match decides: it is set to the form_id for standard form schema
    entries, and a match to anything else (a driver's license) is not a form. The
    user-provided category is only a fallback for when the classifier produced no match, so
    user input never overrides what the classifier saw in the document.
    """
    if blueprint_match_category:
        if get_form_definition(blueprint_match_category):
            return True, blueprint_match_category

        return False, None

    if category and get_form_definition(category):
        return True, category

    return False, None


@dataclass
class _BlurOutcome:
    blur_result: BlurResult | None
    process_status: str | None  # None = not terminal, continue to preclassification
    response_code: ResponseCodes | None
    lines: list[TextractLine] = field(default_factory=list)


@dataclass
class _PreclassificationOutcome:
    process_status: str
    response_code: ResponseCodes
    pre_classification: PreClassificationDdbFields | None
    is_identity_document: bool


def is_selected_for_processing(
    tenant_id: str | None, category_name: str | None
) -> tuple[bool, float | None, float | None]:
    """Return (selected, processing_percentage, processing_assigned_value).

    processing_percentage is None when tenant/category are absent.
    processing_assigned_value is None when percentage is 1.0 (no random value needed).
    """
    if not tenant_id or not category_name:
        return True, None, None

    percent_processed = get_processing_percentage(tenant_id, category_name)

    if percent_processed >= 1.0:
        return True, percent_processed, None

    selected_value = random.random()
    return selected_value < percent_processed, percent_processed, selected_value


# =============================================================================
# BDA processing status setters
# =============================================================================


def set_bda_processing_status_started(
    object_key: str,
    bda_invocation_arn: str,
    bda_project_arn_used: str | None = None,
    used_category_specific_project: bool = False,
    pages_sent_to_bda: int | None = None,
    bda_invoke_duration_seconds: Decimal | None = None,
    retry_count: int | None = None,
) -> None:
    """Mark file processing as started with BDA job ARN.

    Never re-opens a terminal record: if the document already reached a terminal
    status (e.g. Textract identity wrote a result), the update is skipped so a
    later BDA result can't overwrite it.
    """
    condition, non_terminal_values = ProcessStatus.build_ddb_non_terminal_condition()

    try:
        update_ddb(
            UpdateDdbRecord(
                object_key=object_key,
                status=ProcessStatus.STARTED,
                internal_api_response=None,
                bda_invocation_arn=bda_invocation_arn,
                bda_project_arn_used=bda_project_arn_used,
                used_category_specific_project=used_category_specific_project,
                pages_sent_to_bda=pages_sent_to_bda,
                bda_invoke_duration_seconds=bda_invoke_duration_seconds,
                retry_count=retry_count,
            ),
            condition_expression=condition,
            extra_expression_values=non_terminal_values,
        )
    except ClientError as e:
        if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        logger.warning(
            f"Not marking {object_key} as started: record is already terminal "
            f"(BDA invocation {bda_invocation_arn})"
        )


def set_bda_processing_status_not_started(object_key: str) -> None:
    update_ddb(
        UpdateDdbRecord(
            object_key=object_key,
            status=ProcessStatus.NOT_STARTED,
            internal_api_response=None,
        )
    )


def set_processing_status_started(object_key: str, expected_status: str) -> bool:
    """Atomically claim a document by transitioning its status to STARTED.

    Uses a DynamoDB conditional update: succeeds only if the current status
    matches expected_status. Returns True if claimed, False if another
    invocation already claimed it. This prevents duplicate processing from
    concurrent S3-triggered Lambda invocations.
    """
    table_name = get_env_config().document_metadata_table_name
    try:
        ddb_service.update_item(
            table_name,
            {"fileName": object_key},
            "SET processStatus = :new_status",
            {":new_status": ProcessStatus.STARTED.value, ":expected": expected_status},
            condition_expression="processStatus = :expected",
        )
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


# =============================================================================
# Initial record creation
# =============================================================================


def insert_minimal_ddb_record(record: DocumentRecord) -> None:
    """Create initial tracking record from the API upload path.

    Uses upsert_ddb so doc-processor's later upsert_initial_ddb_record can update
    in place (preserving createdAt, job_id, trace_id) rather than overwriting.
    """
    upsert_ddb(
        InitialDdbRecord(
            object_key=record.ddb_key,
            original_file_name=record.original_file_name,
            user_provided_document_category=record.category,
            process_status=record.process_status,
            file_size_bytes=record.file_size_bytes,
            content_type=record.content_type,
            job_id=record.job_id,
            system_document_id=record.system_document_id,
            trace_id=record.trace_id,
            batch_id=record.batch_id,
            external_document_id=record.external_document_id,
            external_system_id=record.external_system_id,
            ai_consent_flag=record.ai_consent_flag if record.ai_consent_flag is not None else True,
            upload_method=record.upload_method,
            upload_source=record.upload_source,
            tenant_id=record.tenant_id,
            api_key_name=record.api_key_name,
            is_demo=record.is_demo,
            is_test_run=record.is_test_run,
            is_compare=record.is_compare,
            ttl_days=record.ttl_days,
        )
    )

    logger.info(
        f"Inserted initial DDB record for {record.ddb_key} with status {record.process_status}"
    )


def _get_blur_outcome(file_bytes: bytes, content_type: str, ddb_key: str) -> _BlurOutcome:
    """Run blur detection and return a terminal process_status if the document is rejected.

    Returns _BlurOutcome with process_status=None when blur detection passes or is
    disabled, signalling the caller to continue to preclassification.
    For images, pre-fetches Textract words and carries them out for use by text-match.
    """
    blur_enabled = is_blur_detection_enabled()
    blur_enforced = is_blur_rejection_enforced()

    if not blur_enabled:
        return _BlurOutcome(
            blur_result=BlurResult(
                is_blurry=False, blur_reason_text=BlurSkipReason.DETECTION_DISABLED
            ),
            process_status=None,
            response_code=None,
        )

    ocr_words: list[TextractWord] = []
    ocr_lines: list[TextractLine] = []
    if content_type and content_type.startswith("image/"):
        try:
            ocr_words, ocr_lines = invoke_words_and_lines_and_track(
                file_bytes, ddb_key=ddb_key, pipeline_step=PipelineStep.PRECLASSIFICATION
            )
        except Exception as e:
            logger.warning(f"Textract word fetch failed before blur detection: {e}")

    blur_result = detect_blur(file_bytes, ddb_key, content_type=content_type, words=ocr_words)

    if blur_result.is_not_document:
        blur_result.blur_reason_text = BlurSkipReason.NOT_A_DOCUMENT

    if blur_result.is_not_document and blur_enforced:
        return _BlurOutcome(
            blur_result,
            ProcessStatus.NO_DOCUMENT_DETECTED,
            ResponseCodes.NO_DOCUMENT_DETECTED,
            lines=ocr_lines,
        )

    if blur_result.is_blurry and blur_enforced:
        return _BlurOutcome(
            blur_result,
            ProcessStatus.BLURRY_DOCUMENT_DETECTED,
            ResponseCodes.BLURRY_DOCUMENT_DETECTED,
            lines=ocr_lines,
        )

    if blur_result.analysis_failed:
        logger.warning("Blur detection failed, continuing with preclassification")

    return _BlurOutcome(blur_result, None, None, lines=ocr_lines)


def _pending_status(content_type: str) -> str:
    return (
        ProcessStatus.PENDING_IMAGE_OPTIMIZATION
        if content_type in FileValidation.GRAYSCALE_CONVERTIBLE
        else ProcessStatus.NOT_STARTED
    )


def _check_blueprint_disabled(document_type: str | None, tenant_id: str | None) -> bool:
    """Return True if document_type is on the tenant's disabled blueprint list."""
    if not document_type or not tenant_id:
        return False
    tenant = get_tenant(tenant_id)
    disabled = tenant.get(TenantRecord.DISABLED_BLUEPRINT_LIST) if tenant else None
    return bool(disabled and document_type in disabled)


def _outcome_from_text_match(
    text_match: PreclassificationMatchResult,
    content_type: str,
    tenant_id: str | None,
) -> _PreclassificationOutcome:
    """Build a _PreclassificationOutcome from a text-match hit."""
    if _check_blueprint_disabled(text_match.matched_document_type, tenant_id):
        logger.info(
            f"Blueprint '{text_match.matched_document_type}' is disabled for tenant {tenant_id}, skipping extraction"
        )
        return _PreclassificationOutcome(
            ProcessStatus.BLUEPRINT_DISABLED,
            ResponseCodes.BLUEPRINT_DISABLED,
            pre_classification=PreClassificationDdbFields(
                blueprint_matched_document_type=text_match.matched_document_type,
                blueprint_match_confidence=text_match.confidence,
                blueprint_match_category=text_match.category,
            ),
            is_identity_document=False,
        )
    return _PreclassificationOutcome(
        _pending_status(content_type),
        ResponseCodes.SUCCESS,
        pre_classification=PreClassificationDdbFields(
            blueprint_matched_document_type=text_match.matched_document_type,
            blueprint_match_confidence=text_match.confidence,
            blueprint_match_category=text_match.category,
            missing_pages=text_match.missing_pages or None,
        ),
        is_identity_document=False,
    )


def _outcome_from_vision_classification(
    file_bytes: bytes,
    content_type: str,
    user_provided_document_category: str | None,
    pages_detected: int | None,
    ddb_key: str,
    tenant_id: str | None,
) -> _PreclassificationOutcome:
    """Run the two parallel Bedrock calls and resolve a _PreclassificationOutcome.

    Both calls are independent network-bound invocations with no data dependency.
    Running them in parallel cuts ~5.3s off the pre-BDA wall-clock time
    (sequential: ~10.8s, parallel: ~5.5s). find_matching_blueprint always fires,
    even for documents that preclassify flags as multi-doc or multipage-inconsistent
    (where the result would be discarded).
    """
    classification_bytes = file_bytes
    if FileValidation.is_pdf_content_type(content_type):
        with tracer.start_as_current_span("pdf.truncate_for_classification"):
            classification_bytes = truncate_pdf_to_pages(
                file_bytes, int(UploadLimits.MAX_PAGES_PER_DOCUMENT)
            )
        with tracer.start_as_current_span("pdf.compress_for_classification"):
            classification_bytes = compress_pdf_for_classification(
                classification_bytes, PreClassificationDefaults.CLASSIFICATION_MAX_IMAGE_PX
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        blueprint_future: Future[PreclassificationMatchResult] = submit_with_otel_context(
            executor, find_matching_blueprint, classification_bytes, content_type, None, ddb_key
        )
        try:
            preclassification = preclassify_document(
                classification_bytes, content_type, user_provided_document_category or None, ddb_key
            )
        except Exception as e:
            logger.error(f"Preclassification failed for {ddb_key}, falling through to BDA: {e}")
            return _PreclassificationOutcome(
                _pending_status(content_type),
                ResponseCodes.SUCCESS,
                pre_classification=None,
                is_identity_document=False,
            )

    if preclassification.max_document_count_on_page > 1:
        return _PreclassificationOutcome(
            ProcessStatus.MULTIPLE_DOCUMENTS_ON_SINGLE_PAGE,
            ResponseCodes.MULTIPLE_DOCUMENTS_ON_SINGLE_PAGE,
            pre_classification=PreClassificationDdbFields.from_results(preclassification, None),
            is_identity_document=False,
        )

    if (
        pages_detected
        and pages_detected > 1
        and preclassification.has_multipage_inconsistency
        and is_multipage_document_flagging_enabled()
    ):
        return _PreclassificationOutcome(
            ProcessStatus.MULTIPLE_DOCUMENTS_IN_MULTIPAGE,
            ResponseCodes.MULTIPLE_DOCUMENTS_IN_MULTIPAGE,
            pre_classification=PreClassificationDdbFields.from_results(preclassification, None),
            is_identity_document=False,
        )

    try:
        blueprint_match = blueprint_future.result()
    except Exception as e:
        logger.error(f"Blueprint matching failed for {ddb_key}, continuing without match: {e}")
        blueprint_match = PreclassificationMatchResult()

    if _check_blueprint_disabled(blueprint_match.matched_document_type, tenant_id):
        logger.info(
            f"Blueprint '{blueprint_match.matched_document_type}' is disabled for tenant {tenant_id}, skipping extraction"
        )
        return _PreclassificationOutcome(
            ProcessStatus.BLUEPRINT_DISABLED,
            ResponseCodes.BLUEPRINT_DISABLED,
            pre_classification=PreClassificationDdbFields.from_results(
                preclassification, blueprint_match
            ),
            is_identity_document=False,
        )

    pre_classification = PreClassificationDdbFields.from_results(preclassification, blueprint_match)
    logger.info(
        "Blueprint match result",
        extra={
            "matched_document_type": blueprint_match.matched_document_type,
            "confidence": blueprint_match.confidence,
            "duration_seconds": str(blueprint_match.duration_seconds),
        },
    )
    return _PreclassificationOutcome(
        _pending_status(content_type),
        ResponseCodes.SUCCESS,
        pre_classification,
        preclassification.is_identity_document,
    )


def _run_preclassification(
    file_bytes: bytes,
    content_type: str,
    user_provided_document_category: str | None,
    pages_detected: int | None,
    ddb_key: str,
    tenant_id: str | None = None,
) -> _PreclassificationOutcome:
    with tracer.start_as_current_span("document.preclassification") as span:
        span.set_attribute("document.content_type", content_type)
        span.set_attribute("document.key", ddb_key)

        text_match = try_text_match_standard_form(file_bytes, content_type)
        if text_match is not None:
            return _outcome_from_text_match(text_match, content_type, tenant_id)

        return _outcome_from_vision_classification(
            file_bytes,
            content_type,
            user_provided_document_category,
            pages_detected,
            ddb_key,
            tenant_id,
        )


def upsert_initial_ddb_record(
    source_bucket_name: str,
    source_object_key: str,
    ddb_key: str,
    original_file_name: str,
    tenant_id: str | None = None,
    upload_date: str | None = None,
    user_provided_document_category: str | None = None,
    job_id: str | None = None,
    trace_id: str | None = None,
    batch_id: str | None = None,
    document_processor_started_at: str | None = None,
    is_document_processor_cold_start: bool | None = None,
    file_bytes: bytes | None = None,
    content_type: str | None = None,
    file_size_bytes: int | None = None,
    s3_fetch_duration_seconds: Decimal | None = None,
    s3_input_written_at: str | None = None,
    s3_preprocessing_written_at: str | None = None,
) -> PreExtractionResult | None:
    """Run preclassification on the S3 object and upsert its DDB record.

    Creates the row if it doesn't exist; updates it in place if it does. Safe
    to call after the API Lambda's insert_minimal_ddb_record - createdAt and
    other minimal-record fields are preserved.

    file_bytes, content_type, and file_size_bytes may be passed in when the
    caller already has them (e.g. from a get_object response), avoiding
    redundant S3 round trips.

    s3_input_written_at is when the source object was written (its LastModified when not
    given). s3_preprocessing_written_at is when the original upload landed in preprocessing,
    the start of the total-time measure; absent for objects that never passed through it.
    """
    with tracer.start_as_current_span("document.process") as span:
        span.set_attribute("document.key", ddb_key)
        span.set_attribute("document.tenant_id", tenant_id or "")

        # Inject traceparent so downstream Lambda workers (bda-result-processor)
        # can extract it from DDB and attach their spans as children of this trace.
        carrier: dict[str, str] = {}
        inject(carrier)
        traceparent = carrier.get("traceparent")

        if not user_provided_document_category:
            logger.warning(f"Warning: user_provided_document_category is None/empty for {ddb_key}")

        if content_type is None:
            content_type = s3_service.get_content_type(source_bucket_name, source_object_key)

        if file_size_bytes is None:
            file_size_bytes = s3_service.get_file_size_bytes(source_bucket_name, source_object_key)

        if file_bytes is None:
            file_bytes = s3_service.get_file_bytes(source_bucket_name, source_object_key)

        if s3_input_written_at is None:
            try:
                s3_input_written_at = s3_service.get_last_modified_at(
                    source_bucket_name, source_object_key
                ).isoformat()
            except Exception as e:
                logger.warning(f"Failed to read S3 LastModified for {source_object_key}: {e}")

        response_code = ResponseCodes.SUCCESS
        internal_api_response: InternalApiResponse | None = None
        process_status = ProcessStatus.PENDING_IMAGE_OPTIMIZATION
        pages_detected = document_utils.get_page_count(file_bytes)
        is_password_protected = document_utils.is_password_protected(file_bytes)
        blur_result: BlurResult | None = None
        processing_percentage: float | None = None
        processing_assigned_value: float | None = None
        pre_classification: PreClassificationDdbFields | None = None
        is_identity_document = False

        # assume document will be processed, but check if it should be excluded by sampling
        is_processing_selected = True

        if not is_password_protected:
            is_processing_selected, processing_percentage, processing_assigned_value = (
                is_selected_for_processing(tenant_id, user_provided_document_category)
            )

        # purposefully not using elif here so that password-protected docs are not subject to sampling
        if is_password_protected:
            process_status = ProcessStatus.PASSWORD_PROTECTED
            response_code = ResponseCodes.PASSWORD_PROTECTED
            if batch_id:
                from documentai_api.utils.batch_operations import increment_resolved_count

                increment_resolved_count(batch_id)

        elif not is_processing_selected:
            logger.info(
                f"{ddb_key} excluded by sampling for category {user_provided_document_category}"
            )
            cloudwatch_service.put_metric_data(
                "DocumentAI/DocumentProcessor",
                "ProcessingExcludedBySampling",
                1,
                dimensions={"Category": user_provided_document_category or "unknown"},
            )

            if tenant_id and upload_date:
                from documentai_api.utils.write_limit import decrement

                decrement(tenant_id, upload_date)

            if batch_id:
                from documentai_api.utils.batch_operations import increment_resolved_count

                increment_resolved_count(batch_id)

            process_status = ProcessStatus.PROCESSING_EXCLUDED
            response_code = ResponseCodes.PROCESSING_EXCLUDED

        else:
            with ThreadPoolExecutor(max_workers=3) as executor:
                blur_future: Future[_BlurOutcome] = submit_with_otel_context(
                    executor, _get_blur_outcome, file_bytes, content_type, ddb_key
                )
                preclassification_future: Future[_PreclassificationOutcome] = (
                    submit_with_otel_context(
                        executor,
                        _run_preclassification,
                        file_bytes,
                        content_type,
                        user_provided_document_category,
                        pages_detected,
                        ddb_key,
                        tenant_id,
                    )
                )
                bbox_future: Future[BboxResult | None] = submit_with_otel_context(
                    executor, get_bbox_if_enabled, file_bytes, content_type, ddb_key
                )

            blur_outcome = blur_future.result()
            preclassification_outcome = preclassification_future.result()
            blur_result = blur_outcome.blur_result

            # For scanned images, blur pre-fetched OCR lines. If preclassification
            # went through vision (no embedded text match), retry with those lines.
            if (
                blur_outcome.lines
                and preclassification_outcome.process_status != ProcessStatus.BLUEPRINT_DISABLED
                and ProcessStatus.is_pending_extraction(preclassification_outcome.process_status)
            ):
                text_match_retry = try_text_match_standard_form(
                    file_bytes, content_type, ocr_lines=blur_outcome.lines
                )
                if text_match_retry is not None:
                    preclassification_outcome = _outcome_from_text_match(
                        text_match_retry, content_type, tenant_id
                    )

            if blur_outcome.process_status is not None:
                process_status = blur_outcome.process_status
                response_code = blur_outcome.response_code or ResponseCodes.SUCCESS
            else:
                process_status = preclassification_outcome.process_status
                response_code = preclassification_outcome.response_code
                pre_classification = preclassification_outcome.pre_classification
                is_identity_document = preclassification_outcome.is_identity_document

        # initial status does not qualify for bda processing
        # create the json response signaling the process is complete
        if not ProcessStatus.is_pending_extraction(process_status) and not is_identity_document:
            internal_api_response = get_internal_api_response(
                object_key=ddb_key,
                response_code=response_code,
                matched_document_class=None,
                user_provided_document_category=user_provided_document_category,
            )

        is_standard_form, matched_standard_form_id = _detect_standard_form(
            user_provided_document_category,
            blueprint_match_category=pre_classification.blueprint_match_category
            if pre_classification
            else None,
        )

        upsert_ddb(
            InitialDdbRecord(
                object_key=ddb_key,
                original_file_name=original_file_name,
                user_provided_document_category=user_provided_document_category,
                process_status=process_status,
                internal_api_response=internal_api_response,
                file_size_bytes=file_size_bytes,
                content_type=content_type,
                pages_detected=pages_detected,
                job_id=job_id,
                trace_id=trace_id,
                batch_id=batch_id,
                is_document_blurry=blur_result.is_blurry if blur_result else False,
                blur_analysis_failed=blur_result.analysis_failed if blur_result else False,
                ocr_avg_word_confidence=blur_result.avg_confidence if blur_result else None,
                document_word_count=blur_result.word_count if blur_result else None,
                blur_llm_checked=blur_result.llm_checked if blur_result else False,
                blur_quadrant_stats=blur_result.quadrant_stats if blur_result else None,
                blur_reason_text=blur_result.blur_reason_text
                if blur_result
                else BlurSkipReason.from_status(process_status),
                blur_detection_duration_seconds=blur_result.duration_seconds
                if blur_result
                else None,
                is_password_protected=is_password_protected,
                pre_classification=pre_classification,
                document_processor_started_at=document_processor_started_at,
                is_document_processor_cold_start=is_document_processor_cold_start,
                processing_percentage=processing_percentage,
                processing_assigned_value=processing_assigned_value,
                s3_fetch_duration_seconds=s3_fetch_duration_seconds,
                s3_input_written_at=s3_input_written_at,
                s3_preprocessing_written_at=s3_preprocessing_written_at,
                traceparent=traceparent,
                is_standard_form=is_standard_form,
                matched_standard_form_id=matched_standard_form_id,
            )
        )

        # explicitly remove file reference to free memory
        del file_bytes

        if ProcessStatus.is_pending_extraction(process_status) or is_identity_document:
            return PreExtractionResult(
                bbox_future=bbox_future
                if ProcessStatus.is_pending_extraction(process_status)
                else None,
                is_identity_document=is_identity_document,
                matched_standard_form_id=matched_standard_form_id,
            )

        # finalize v1 response for terminal pre-extraction statuses
        finalize_v1_response(ddb_key, process_status)

        return None
