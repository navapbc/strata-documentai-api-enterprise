import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from opentelemetry.propagate import inject
from pydantic import BaseModel

from documentai_api.config.env import get_env_config
from documentai_api.constants.defaults import BedrockDefaults, TTLDefaults
from documentai_api.constants.processing import (
    DeletionType,
    ExtractMethod,
    GuardDutyScanStatus,
    LlmTokenDirection,
    PipelineOperation,
    PipelineStep,
    ProcessStatus,
)
from documentai_api.dtos.classification import ClassificationData
from documentai_api.dtos.ddb import InitialDdbRecord, UpdateDdbRecord
from documentai_api.dtos.llm_usage import LlmTokenKey, LlmTokenUsage
from documentai_api.dtos.processing import (
    CropResult,
    InternalApiResponse,
    OptimizationResult,
    ProcessingTimes,
)
from documentai_api.dtos.service_cost import ServiceCostKey
from documentai_api.logging import get_logger
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.services import ddb as ddb_service
from documentai_api.services import s3 as s3_service
from documentai_api.services import sqs as sqs_service
from documentai_api.services.aws_client_factory import AWSClientFactory
from documentai_api.utils import s3 as s3_utils
from documentai_api.utils.bda import extract_region_from_bda_arn
from documentai_api.utils.dates import get_ttl_epoch_in_days
from documentai_api.utils.extraction_timing import (
    calculate_field_metrics as _calculate_field_metrics,
)
from documentai_api.utils.extraction_timing import (
    calculate_processing_times,
    calculate_wait_time,
)
from documentai_api.utils.llm_cost import (
    compute_llm_input_cost,
    compute_llm_output_cost,
    compute_service_cost,
)

logger = get_logger(__name__)


def assert_uploaded_file_exists(record: dict[str, Any], input_location: str) -> None:
    """Check that the original uploaded file exists in S3, raising HTTPException if not.

    Short-circuits on s3InputPurgedAt: if the purged-file-processor has already
    stamped the record, the file is definitively gone and no S3 call is needed.
    Otherwise falls back to a HeadObject + lifecycle config lookup to craft a
    lifecycle-aware message for the window between expiry and the Lambda running.

    The key is rebuilt from the record (rather than passed in) so the check always
    targets the file this record describes; callers build the same key for the presign.
    """
    from fastapi import HTTPException

    file_name = record.get(DocumentMetadata.FILE_NAME, "")
    tenant_id = record.get(DocumentMetadata.TENANT_ID, "")
    bucket, key = s3_utils.get_bucket_and_key(input_location, tenant_id, file_name)

    purged_at = record.get(DocumentMetadata.S3_INPUT_PURGED_AT)
    if purged_at:
        raise HTTPException(
            status_code=404,
            detail=f"Preview file no longer exists - purged on {purged_at}",
        )

    if s3_utils.object_exists(bucket, key):
        return

    detail = "Preview file no longer exists"
    created_at = record.get(DocumentMetadata.CREATED_AT)
    days = s3_utils.get_lifecycle_expiration_days(bucket, key)
    if created_at and days:
        # createdAt is written as an offset-aware UTC ISO string by upsert_ddb, so the
        # subtraction is safe; ValueError only covers a malformed value.
        try:
            age_days = (datetime.now(UTC) - datetime.fromisoformat(created_at)).days
            if age_days >= days:
                detail = f"Preview file no longer exists - files are purged after {days} days"
        except ValueError:
            pass

    raise HTTPException(status_code=404, detail=detail)


def _calculate_bda_processing_times(object_key: str, completion_time: datetime) -> ProcessingTimes:
    """Calculate BDA processing timing metrics.

    Delegates to extraction.calculate_processing_times with the DDB record.
    """
    ddb_record = get_ddb_record(object_key)
    if ddb_record is None:
        return ProcessingTimes()
    return calculate_processing_times(ddb_record, completion_time)


def _calculate_wait_time(object_key: str) -> Decimal | None:
    """Calculate wait time from file creation to extraction start."""
    ddb_record = get_ddb_record(object_key)
    if ddb_record is None:
        return None
    return calculate_wait_time(ddb_record)


def _build_completion_timing(
    object_key: str, bda_output_s3_uri: str | None
) -> tuple[list[str], dict[str, Any]]:
    """Build completion timing updates."""
    updates: list[str] = []
    values: dict[str, Any] = {}

    ddb_record = get_ddb_record(object_key)
    # record doesn't exist yet (eg. pre-ddb insert failure), skip bda timing
    if ddb_record is None:
        return updates, values

    if ddb_record.get(DocumentMetadata.BDA_STARTED_AT) or ddb_record.get(
        DocumentMetadata.EXTRACTION_STARTED_AT
    ):
        completed_time = datetime.now(UTC)

        # use S3 LastModified timestamp if available
        if bda_output_s3_uri:
            try:
                bucket, key = s3_utils.parse_s3_uri(bda_output_s3_uri)
                completed_time = s3_service.get_last_modified_at(bucket, key)
                logger.info(f"Using S3 LastModified for extractionCompletedAt: {completed_time}")
            except Exception as e:
                logger.warning(
                    f"Failed to get S3 timestamp for extractionCompletedAt, using current time: {e}"
                )

        updates.append(f"{DocumentMetadata.EXTRACTION_COMPLETED_AT} = :extractionCompletedAt")
        values[":extractionCompletedAt"] = completed_time.isoformat()

        updates.append(f"{DocumentMetadata.PROCESSED_DATE} = :processedDate")
        values[":processedDate"] = completed_time.strftime("%Y-%m-%d")

        timing_data = _calculate_bda_processing_times(object_key, completed_time)

        if timing_data.total_processing_time_seconds:
            updates.append(
                f"{DocumentMetadata.TOTAL_PROCESSING_TIME_SECONDS} = :totalProcessingTime"
            )
            values[":totalProcessingTime"] = timing_data.total_processing_time_seconds

        if timing_data.bda_processing_time_seconds:
            updates.append(
                f"{DocumentMetadata.EXTRACTION_PROCESSING_TIME_SECONDS} = :extractionProcessingTime"
            )
            values[":extractionProcessingTime"] = timing_data.bda_processing_time_seconds

    return updates, values


def _build_timing_updates(
    object_key: str, status: str, bda_output_s3_uri: str | None
) -> tuple[str, dict[str, Any]]:
    """Handle all timing-related updates for different statuses."""
    status = status.value if isinstance(status, ProcessStatus) else status

    updates = []
    values: dict[str, Any] = {}

    if status == ProcessStatus.STARTED:
        now_iso = datetime.now(UTC).isoformat()
        updates.append(f"{DocumentMetadata.EXTRACTION_STARTED_AT} = :extractionStartedAt")
        values[":extractionStartedAt"] = now_iso

        try:
            wait_time = _calculate_wait_time(object_key)
            updates.append(
                f"{DocumentMetadata.EXTRACTION_WAIT_TIME_SECONDS} = :extractionWaitTimeSeconds"
            )
            values[":extractionWaitTimeSeconds"] = wait_time
        except Exception as e:
            logger.error(f"Failed to calculate extraction wait time for {object_key}: {e}")

    elif ProcessStatus.is_completed(status):
        completion_updates, completion_values = _build_completion_timing(
            object_key, bda_output_s3_uri
        )
        updates.extend(completion_updates)
        values.update(completion_values)

    return ", ".join(updates), values


def _build_update_expression(
    status: str,
    data: ClassificationData | None,
    internal_api_response: InternalApiResponse | None,
    v1_api_response: str | None,
    extraction_method: ExtractMethod,
    bda_invocation_arn: str | None = None,
    bda_project_arn_used: str | None = None,
    used_category_specific_project: bool = False,
    error_message: str | None = None,
    below_extraction_confidence_floor: bool = False,
    extraction_rules_configured: bool | None = None,
    missing_required_field_list: list[str] | None = None,
    required_field_list: list[str] | None = None,
    applied_extraction_confidence_floor: float | None = None,
    used_default_confidence_floor: bool | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build DynamoDB update expression and values."""
    updates = [
        f"{DocumentMetadata.PROCESS_STATUS} = :processStatus",
        f"{DocumentMetadata.UPDATED_AT} = :updatedAt",
    ]

    values: dict[str, Any] = {":processStatus": status, ":updatedAt": datetime.now(UTC).isoformat()}

    if data:
        metrics = _calculate_field_metrics(data)

        field_mappings = {
            DocumentMetadata.BDA_OUTPUT_S3_URI: data.bda_output_s3_uri,
            DocumentMetadata.BDA_MATCHED_BLUEPRINT_NAME: data.matched_blueprint_name,
            DocumentMetadata.BDA_MATCHED_BLUEPRINT_CONFIDENCE: data.matched_blueprint_confidence,
            DocumentMetadata.FIELD_CONFIDENCE_SCORES: data.field_confidence_scores,
            DocumentMetadata.ADDITIONAL_INFO: data.additional_info,
            DocumentMetadata.BDA_MATCHED_DOCUMENT_CLASS: data.matched_document_class,
            DocumentMetadata.BDA_MATCHED_BLUEPRINT_FIELD_EMPTY_LIST: data.field_empty_list,
            DocumentMetadata.BDA_MATCHED_BLUEPRINT_FIELD_MISSING_GEOMETRY_LIST: data.field_missing_geometry_list,
            DocumentMetadata.BDA_MATCHED_BLUEPRINT_FIELD_BELOW_THRESHOLD_LIST: data.field_below_threshold_list,
            DocumentMetadata.BDA_MATCHED_BLUEPRINT_FIELD_COUNT: metrics.field_count,
            DocumentMetadata.BDA_MATCHED_BLUEPRINT_FIELD_COUNT_NOT_EMPTY: metrics.field_count_not_empty,
            DocumentMetadata.BDA_MATCHED_BLUEPRINT_FIELD_NOT_EMPTY_AVG_CONFIDENCE: metrics.field_not_empty_avg_confidence,
        }

        for ddb_field, value in field_mappings.items():
            if value is not None:
                param_key = f":{ddb_field.lower().replace('_', '')}"
                updates.append(f"{ddb_field} = {param_key}")

                if isinstance(value, (list, dict)):
                    values[param_key] = json.dumps(value)
                elif isinstance(value, float):
                    values[param_key] = Decimal(str(value))
                else:
                    values[param_key] = value

    if internal_api_response:
        updates.append(f"{DocumentMetadata.RESPONSE_CODE} = :responseCode")
        values[":responseCode"] = internal_api_response.response_code

    if v1_api_response:
        updates.append(f"{DocumentMetadata.V1_API_RESPONSE_JSON} = :v1ResponseJson")
        values[":v1ResponseJson"] = json.dumps(v1_api_response)

    if bda_invocation_arn:
        updates.append(f"{DocumentMetadata.BDA_INVOCATION_ARN} = :bdaInvocationArn")
        values[":bdaInvocationArn"] = bda_invocation_arn

        bda_region = (
            extract_region_from_bda_arn(bda_invocation_arn)
            or BedrockDefaults.BDA_REGION_NOT_AVAILABLE
        )

        bda_invocation_id = bda_invocation_arn.split("/")[
            -1
        ]  # invocation ID is last segment of ARN
        updates.append(f"{DocumentMetadata.BDA_INVOCATION_ID} = :bdaInvocationId")
        values[":bdaInvocationId"] = bda_invocation_id

        updates.append(f"{DocumentMetadata.BDA_REGION_USED} = :bdaRegion")
        values[":bdaRegion"] = bda_region

        updates.append(f"{DocumentMetadata.EXTRACT_METHOD} = :extractMethod")
        values[":extractMethod"] = extraction_method.value

    if bda_project_arn_used:
        updates.append(f"{DocumentMetadata.BDA_PROJECT_ARN_USED} = :bdaProjectArn")
        values[":bdaProjectArn"] = bda_project_arn_used

    if used_category_specific_project:
        updates.append(
            f"{DocumentMetadata.USED_CATEGORY_SPECIFIC_PROJECT} = :usedCategorySpecificProject"
        )
        values[":usedCategorySpecificProject"] = True

    if error_message:
        updates.append(f"{DocumentMetadata.ERROR_MESSAGE} = :errorMessage")
        values[":errorMessage"] = error_message

    if below_extraction_confidence_floor:
        updates.append(f"{DocumentMetadata.BELOW_EXTRACTION_CONFIDENCE_FLOOR} = :belowFloor")
        values[":belowFloor"] = True

    if extraction_rules_configured is not None:
        updates.append(
            f"{DocumentMetadata.EXTRACTION_RULES_CONFIGURED} = :extractionRulesConfigured"
        )
        values[":extractionRulesConfigured"] = extraction_rules_configured

    if missing_required_field_list is not None:
        updates.append(
            f"{DocumentMetadata.MISSING_REQUIRED_FIELD_LIST} = :missingRequiredFieldList"
        )
        values[":missingRequiredFieldList"] = json.dumps(missing_required_field_list)

    if required_field_list is not None:
        updates.append(f"{DocumentMetadata.REQUIRED_FIELD_LIST} = :requiredFieldList")
        values[":requiredFieldList"] = json.dumps(required_field_list)

    if applied_extraction_confidence_floor is not None:
        updates.append(
            f"{DocumentMetadata.EXTRACTION_CONFIDENCE_THRESHOLD} = :extractionConfidenceThreshold"
        )
        values[":extractionConfidenceThreshold"] = Decimal(str(applied_extraction_confidence_floor))

    if used_default_confidence_floor is not None:
        updates.append(
            f"{DocumentMetadata.USED_DEFAULT_EXTRACTION_CONFIDENCE_THRESHOLD} = :usedDefaultExtractionConfidenceThreshold"
        )
        values[":usedDefaultExtractionConfidenceThreshold"] = used_default_confidence_floor

    return "SET " + ", ".join(updates), values


def _execute_ddb_update(
    object_key: str,
    update_expression: str,
    expression_values: dict[str, Any],
    expression_names: dict[str, str] | None = None,
    condition_expression: str | None = None,
) -> None:
    """Execute the DynamoDB update."""
    table_name = get_env_config().document_metadata_table_name
    key = {"fileName": object_key}

    ddb_service.update_item(
        table_name,
        key,
        update_expression,
        expression_values,
        expression_names,
        condition_expression=condition_expression,
    )


def _send_record_to_metrics_queue(object_key: str) -> None:
    """Write object key to SQS queue."""
    try:
        queue_url = get_env_config().ddb_metrics_input_queue_url

        if not queue_url:
            msg = "DDB_METRICS_INPUT_QUEUE_URL environment variable not set, skipping metrics"
            logger.warning(msg)
            # do not raise an exception here. metrics are optional and shouldn't
            # prevent process from completing successfully
            return

        table_name = get_env_config().document_metadata_table_name
        key = {"fileName": object_key}
        ddb_record = ddb_service.get_item(table_name, key)

        if not ddb_record:
            logger.warning(f"DDB record not found for {object_key}, skipping metrics")
            return

        if ddb_record.get(DocumentMetadata.IS_COMPARE):
            logger.info(f"Skipping metrics queue for compare document {object_key}")
            return

        # Inject traceparent into SQS MessageAttributes so metrics-processor can
        # attach its spans as children of the originating document trace.
        carrier: dict[str, str] = {}
        inject(carrier)
        message_attributes = {
            k: {"DataType": "String", "StringValue": v} for k, v in carrier.items()
        }

        sqs_service.send_message(
            queue_url, json.dumps(ddb_record, default=str), message_attributes or None
        )
        logger.info(f"Successfully sent {object_key} to SQS queue")

    except Exception as e:
        logger.error(f"Failed to send {object_key} to SQS queue: {e}")


def query_stale_documents(created_before: datetime) -> list[dict[str, Any]]:
    """Query the status+created_at GSI for all non-terminal records created before the given datetime."""
    config = get_env_config()
    table_name = config.documentai_document_metadata_table_name
    index_name = config.documentai_document_metadata_status_created_at_index_name
    if not table_name or not index_name:
        raise ValueError(
            "documentai_document_metadata_table_name and documentai_document_metadata_status_created_at_index_name must be set"
        )
    cutoff_iso = created_before.isoformat()
    statuses = ProcessStatus.non_terminal()
    table = AWSClientFactory.get_ddb_table(table_name)

    def _query_by_status(status: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        last_key = None
        while True:
            kwargs: dict[str, Any] = {
                "IndexName": index_name,
                "KeyConditionExpression": (
                    Key(DocumentMetadata.PROCESS_STATUS).eq(status)
                    & Key(DocumentMetadata.CREATED_AT).lt(cutoff_iso)
                ),
            }
            if last_key:
                kwargs["ExclusiveStartKey"] = last_key
            response = table.query(**kwargs)
            items.extend(response.get("Items", []))
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                break
        return items

    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=len(statuses)) as executor:
        futures = {executor.submit(_query_by_status, s): s for s in statuses}
        for future in as_completed(futures):
            status = futures[future]
            try:
                results.extend(future.result())
            except Exception as e:
                logger.error(f"Failed to query stale records for status {status!r}: {e}")
    return results


def stamp_optimization_metrics(
    ddb_key: str,
    crop_result: CropResult,
    grayscale_applied: bool,
    processed_file_size_bytes: int | None,
    opt_result: OptimizationResult | None = None,
) -> None:
    """Write image optimization metrics to the document metadata record."""
    field_map = {
        DocumentMetadata.CROP_BOUNDING_BOX: str(list(crop_result.bounding_box))
        if crop_result.bounding_box
        else None,
        DocumentMetadata.CROP_RETAINED_PERCENTAGE: crop_result.retained_percentage,
        DocumentMetadata.CROP_DURATION_SECONDS: crop_result.duration_seconds,
        DocumentMetadata.CROP_MODEL_ID: crop_result.model_id,
        DocumentMetadata.GRAYSCALE_CONVERSION: grayscale_applied,
        DocumentMetadata.PROCESSED_FILE_SIZE_BYTES: processed_file_size_bytes,
        DocumentMetadata.IMAGE_OPT_CROP_BLOCK_DURATION_SECONDS: opt_result.crop_block_duration_seconds
        if opt_result
        else None,
        DocumentMetadata.IMAGE_OPT_WRITE_DURATION_SECONDS: opt_result.write_duration_seconds
        if opt_result
        else None,
    }
    updates = []
    values: dict[str, Any] = {}
    for field, value in field_map.items():
        if value is not None:
            param = f":{field[0].lower()}{field[1:]}"
            updates.append(f"{field} = {param}")
            values[param] = value
    if updates:
        _execute_ddb_update(ddb_key, "SET " + ", ".join(updates), values)


def stamp_malware_scan_result(
    ddb_key: str,
    started_at: str,
    completed_at: str,
    scan_status: str,
) -> None:
    """Write malware scan fields to the document metadata record.

    Uses if_not_exists on started_at so the first scan time sticks.
    Raises ClientError(ConditionalCheckFailedException) if THREATS_FOUND is already set.
    """
    _execute_ddb_update(
        ddb_key,
        (
            f"SET {DocumentMetadata.MALWARE_SCAN_STARTED_AT} = if_not_exists({DocumentMetadata.MALWARE_SCAN_STARTED_AT}, :startedAt), "
            f"{DocumentMetadata.MALWARE_SCAN_COMPLETED_AT} = :completedAt, "
            f"{DocumentMetadata.MALWARE_SCAN_STATUS} = :status"
        ),
        {
            ":startedAt": started_at,
            ":completedAt": completed_at,
            ":status": scan_status,
            ":threats": GuardDutyScanStatus.THREATS_FOUND,
        },
        condition_expression=(
            f"attribute_not_exists({DocumentMetadata.MALWARE_SCAN_STATUS})"
            f" OR {DocumentMetadata.MALWARE_SCAN_STATUS} <> :threats"
        ),
    )


def stamp_reaped_status(file_name: str, status: ProcessStatus, reason: str | None = None) -> None:
    """Write a terminal status onto a stale record, conditioned on it still being non-terminal.

    Raises ClientError(ConditionalCheckFailedException) if the pipeline already
    completed the record.
    """
    expr = f"SET {DocumentMetadata.PROCESS_STATUS} = :s, {DocumentMetadata.UPDATED_AT} = :u"
    values: dict[str, Any] = {":s": status, ":u": datetime.now(UTC).isoformat()}

    if reason:
        expr += f", {DocumentMetadata.ERROR_MESSAGE} = :e"
        values[":e"] = reason

    condition, non_terminal_values = ProcessStatus.build_ddb_non_terminal_condition()
    _execute_ddb_update(
        file_name, expr, {**values, **non_terminal_values}, condition_expression=condition
    )


def get_user_provided_document_category(object_key: str) -> str | None:
    """Get the tenant-provided document category for a file, or None if unset.

    Categories are free-form and stored verbatim; the attribute is simply absent
    when none was provided at upload. Callers treat None as "no category provided".
    """
    ddb_record = get_ddb_record(object_key)
    if ddb_record is None:
        return None

    return ddb_record.get(DocumentMetadata.USER_PROVIDED_DOCUMENT_CATEGORY)


def get_ddb_record(object_key: str) -> dict[str, Any] | None:
    """Get DDB record by file name. Raises ValueError if not found."""
    table_name = get_env_config().document_metadata_table_name
    key = {"fileName": object_key}
    item = ddb_service.get_item(table_name, key)

    if not item:
        return None

    return item


def get_ddb_by_job_id(job_id: str) -> dict[str, Any] | None:
    """Get document metadata record by job ID."""
    table_name = get_env_config().document_metadata_table_name
    index_name = get_env_config().document_metadata_job_id_index_name
    items = ddb_service.query_by_key(table_name, index_name, "jobId", job_id)
    return items[0] if items else None


def update_ddb(
    data: UpdateDdbRecord,
    condition_expression: str | None = None,
    extra_expression_values: dict[str, Any] | None = None,
) -> None:
    """Update DynamoDB processing status for a file."""
    try:
        update_expr, expr_values = _build_update_expression(
            status=data.status,
            data=data.data,
            internal_api_response=data.internal_api_response,
            v1_api_response=None,
            extraction_method=data.extraction_method,
            bda_invocation_arn=data.bda_invocation_arn,
            bda_project_arn_used=data.bda_project_arn_used,
            used_category_specific_project=data.used_category_specific_project,
            error_message=data.error_message,
            below_extraction_confidence_floor=data.below_extraction_confidence_floor,
            extraction_rules_configured=data.extraction_rules_configured,
            missing_required_field_list=data.missing_required_field_list,
            required_field_list=data.required_field_list,
            applied_extraction_confidence_floor=data.applied_extraction_confidence_floor,
            used_default_confidence_floor=data.used_default_confidence_floor,
        )

        if data.pages_sent_to_bda is not None:
            update_expr += f", {DocumentMetadata.PAGES_SENT_TO_BDA} = :pagesSentToBda"
            expr_values[":pagesSentToBda"] = data.pages_sent_to_bda

        if data.bda_invoke_duration_seconds is not None:
            update_expr += f", {DocumentMetadata.BDA_INVOKE_DURATION_SECONDS} = :bdaInvokeDs"
            expr_values[":bdaInvokeDs"] = data.bda_invoke_duration_seconds

        if data.retry_count is not None:
            update_expr += f", {DocumentMetadata.RETRY_COUNT} = :retryCount"
            expr_values[":retryCount"] = data.retry_count

        if data.result_processor_started_at is not None:
            update_expr += f", {DocumentMetadata.RESULT_PROCESSOR_STARTED_AT} = :rpStartedAt"
            expr_values[":rpStartedAt"] = data.result_processor_started_at

        timing_updates, timing_values = _build_timing_updates(
            data.object_key,
            data.status,
            bda_output_s3_uri=data.data.bda_output_s3_uri if data.data else None,
        )
        if timing_updates:
            update_expr += f", {timing_updates}"
            expr_values.update(timing_values)

        _execute_ddb_update(
            data.object_key,
            update_expr,
            {**expr_values, **(extra_expression_values or {})},
            condition_expression=condition_expression,
        )
        if ProcessStatus.is_classified(data.status):
            _send_record_to_metrics_queue(data.object_key)

    except Exception as e:
        logger.error(f"Failed to update DDB status: {e}")
        raise


def set_extract_method(object_key: str, method: ExtractMethod, started_at: str) -> None:
    """Record which extraction engine is processing this document and when it started.

    Used by non-BDA extraction engines (e.g. Textract) that need to stamp the
    method independently of the standard update_ddb/STARTED flow, which handles
    the BDA case inline via _build_update_expression.
    """
    _execute_ddb_update(
        object_key,
        (
            f"SET {DocumentMetadata.EXTRACTION_STARTED_AT} = :start, "
            f"{DocumentMetadata.EXTRACT_METHOD} = :method"
        ),
        {
            ":start": started_at,
            ":method": method.value,
        },
    )


def sum_token_usage_by_model(object_key: str) -> dict[str, dict[str, int]]:
    """Return per-model token totals for a document, across all reasons."""
    totals: dict[str, dict[str, int]] = {}
    for usage in get_token_usage_by_reason(object_key):
        bucket = totals.setdefault(usage.model_id, {"inputTokens": 0, "outputTokens": 0})
        bucket["inputTokens"] += usage.input_tokens
        bucket["outputTokens"] += usage.output_tokens
    return totals


def get_token_usage_by_reason(object_key: str) -> list[LlmTokenUsage]:
    """Return one LlmTokenUsage per model + pipeline_step + operation for a document.

    Reads both flat keys ({model}#{pipeline_step}#{operation}#{direction} -> count),
    folding each #in/#out pair together, and legacy nested-map keys
    ({model}#{operation} or {model}#{pipeline_step}#{operation} ->
    {inputTokens, outputTokens}).
    """
    record = get_ddb_record(object_key)
    tokens_by_model = (record.get(DocumentMetadata.TOKENS_BY_MODEL) or {}) if record else {}
    totals: dict[tuple[str, str, str], list[int]] = {}
    for raw_key, value in tokens_by_model.items():
        tk = LlmTokenKey.parse(raw_key)
        if tk is not None:
            counts = totals.setdefault((tk.model_id, tk.pipeline_step, tk.operation), [0, 0])
            counts[0 if tk.is_input else 1] += int(value)
            continue

        if not isinstance(value, dict):
            logger.warning(f"Skipping unrecognized tokensByModel key {raw_key!r} on {object_key}")
            continue

        parts = raw_key.split("#")
        pipeline_step = parts[1] if len(parts) == 3 else ""
        operation = parts[-1] if len(parts) > 1 else ""
        counts = totals.setdefault((parts[0], pipeline_step, operation), [0, 0])
        counts[0] += int(value.get("inputTokens", 0))
        counts[1] += int(value.get("outputTokens", 0))

    return [
        LlmTokenUsage(model_id, pipeline_step, operation, input_tokens, output_tokens)
        for (model_id, pipeline_step, operation), (input_tokens, output_tokens) in totals.items()
    ]


# Cheapest priced rate is $0.035 per 1M tokens (3.5e-8 per token), so 10 places
# keeps single-token precision while dropping float noise like 0.0000768000000001.
_COST_DECIMAL_PLACES = 10


def _cost_to_decimal(cost: float) -> Decimal:
    return Decimal(str(round(cost, _COST_DECIMAL_PLACES)))


def write_tokens_by_model(
    object_key: str,
    model_id: str,
    pipeline_step: PipelineStep,
    operation: PipelineOperation,
    input_tokens: int,
    output_tokens: int,
) -> None:
    """Accumulate per-model, per-pipeline-step token counts and costs into tokensByModel and estimatedCost.

    Uses ADD so concurrent/repeated calls accumulate rather than overwrite.
    Keys are {model}#{pipeline_step}#{operation}#{direction} with numeric values.

    estimatedCost is the document's whole cost map, not only LLM cost: this writes
    its LLM entries, and per-page BDA/Textract costs are written into the same map
    by write_service_cost with unit "pages" (see DocumentMetadata.ESTIMATED_COST).
    """
    tk_in = LlmTokenKey(
        model_id=model_id,
        pipeline_step=pipeline_step,
        operation=operation,
        direction=LlmTokenDirection.IN,
    )
    tk_out = LlmTokenKey(
        model_id=model_id,
        pipeline_step=pipeline_step,
        operation=operation,
        direction=LlmTokenDirection.OUT,
    )
    in_cost = compute_llm_input_cost(model_id, input_tokens)
    out_cost = compute_llm_output_cost(model_id, output_tokens)
    add_expr = (
        f"{DocumentMetadata.TOKENS_BY_MODEL}.#kin :in, "
        f"{DocumentMetadata.TOKENS_BY_MODEL}.#kout :out"
    )
    expr_values: dict[str, Any] = {
        ":in": Decimal(input_tokens),
        ":out": Decimal(output_tokens),
    }
    expr_names: dict[str, str] = {
        "#kin": str(tk_in),
        "#kout": str(tk_out),
    }

    if in_cost is not None:
        add_expr += f", {DocumentMetadata.ESTIMATED_COST}.#kcin :cin"
        expr_values[":cin"] = _cost_to_decimal(in_cost)
        expr_names["#kcin"] = str(tk_in)
    if out_cost is not None:
        add_expr += f", {DocumentMetadata.ESTIMATED_COST}.#kcout :cout"
        expr_values[":cout"] = _cost_to_decimal(out_cost)
        expr_names["#kcout"] = str(tk_out)
    _execute_ddb_update(
        object_key,
        f"ADD {add_expr}",
        expr_values,
        expression_names=expr_names,
    )


def write_service_cost(ddb_key: str, cost_key: ServiceCostKey, pages: int) -> None:
    """Accumulate a per-page service cost (BDA/Textract) into estimatedCost and pagesByService.

    The cost is priced from the key and page count, so callers can't record an arbitrary
    amount. Uses ADD so repeated calls accumulate. Both the dollar amount and the page count
    are stored under the same key, in their respective maps.
    """
    _execute_ddb_update(
        ddb_key,
        f"ADD {DocumentMetadata.ESTIMATED_COST}.#k :cost, {DocumentMetadata.PAGES_BY_SERVICE}.#k :pages",
        {
            ":cost": _cost_to_decimal(compute_service_cost(cost_key, pages)),
            ":pages": Decimal(pages),
        },
        expression_names={"#k": str(cost_key)},
    )


def _apply_ddb_fields(
    model: BaseModel,
    set_fields: dict[str, Any],
    expr_fields: list[str],
    expr_values: dict[str, Any],
) -> None:
    """Append DDB expression clauses for fields with ddb metadata that were explicitly set."""
    for field_name, field_info in type(model).model_fields.items():
        if field_name not in set_fields:
            continue

        extra = field_info.json_schema_extra

        if not isinstance(extra, dict) or "ddb_attr" not in extra:
            continue

        value = set_fields[field_name]

        # skip explicit None: leave the attribute absent rather than writing a
        # DynamoDB NULL (sparse items are idiomatic; absent == "not provided")
        if value is None:
            continue

        if isinstance(value, float):
            value = Decimal(str(value))
        elif isinstance(value, dict):
            value = json.dumps(value)

        ddb_attr = str(extra["ddb_attr"])
        ddb_param = str(extra["ddb_param"])
        expr_fields.append(f"{ddb_attr} = {ddb_param}")
        expr_values[ddb_param] = value


def stamp_s3_input_purged_at(file_name: str, purged_at: str) -> bool:
    """Write s3InputPurgedAt on an existing record.

    Uses if_not_exists so the first purge time sticks.
    Returns True if the record existed and was updated, False if already gone.
    """
    return _stamp_s3_purged_at(file_name, DocumentMetadata.S3_INPUT_PURGED_AT, purged_at)


def stamp_s3_output_purged_at(file_name: str, purged_at: str) -> bool:
    """Write s3OutputPurgedAt on an existing record.

    Uses if_not_exists so the first purge time sticks when multiple output
    objects expire and each fires its own event.
    Returns True if the record existed and was updated, False if already gone.
    """
    return _stamp_s3_purged_at(file_name, DocumentMetadata.S3_OUTPUT_PURGED_AT, purged_at)


def _stamp_s3_purged_at(file_name: str, field: str, purged_at: str) -> bool:
    try:
        _execute_ddb_update(
            file_name,
            f"SET {field} = if_not_exists({field}, :purgedAt)",
            {":purgedAt": purged_at},
            condition_expression=f"attribute_exists({DocumentMetadata.FILE_NAME})",
        )
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def mark_document_deleted(object_key: str, deletion_type: DeletionType) -> None:
    """Mark a document-metadata record DELETED and record soft vs hard delete."""
    update_expr = (
        f"SET {DocumentMetadata.PROCESS_STATUS} = :status, "
        f"{DocumentMetadata.DELETION_TYPE} = :deletionType, "
        f"{DocumentMetadata.UPDATED_AT} = :updatedAt"
    )
    expr_values: dict[str, Any] = {
        ":status": ProcessStatus.DELETED.value,
        ":deletionType": deletion_type.value,
        ":updatedAt": datetime.now(UTC).isoformat(),
    }
    _execute_ddb_update(object_key, update_expr, expr_values)


def upsert_ddb(data: InitialDdbRecord) -> None:
    """Upsert a document-metadata DDB row by file name.

    Creates the row if missing, updates it in place if present. `createdAt` is
    set only on initial create (preserved on subsequent calls via if_not_exists);
    `updatedAt` is always refreshed.
    """
    try:
        now = datetime.now(UTC).isoformat()

        expr_fields: list[str] = [
            f"{DocumentMetadata.ORIGINAL_FILE_NAME} = if_not_exists({DocumentMetadata.ORIGINAL_FILE_NAME}, :originalFileName)",
            f"{DocumentMetadata.ORIGINAL_FILE_NAME_LOWER} = if_not_exists({DocumentMetadata.ORIGINAL_FILE_NAME_LOWER}, :originalFileNameLower)",
            f"{DocumentMetadata.PROCESS_STATUS} = :processStatus",
            f"{DocumentMetadata.CREATED_AT} = if_not_exists({DocumentMetadata.CREATED_AT}, :now)",
            f"{DocumentMetadata.UPDATED_AT} = :now",
            f"{DocumentMetadata.IS_PASSWORD_PROTECTED} = :pwProt",
            f"{DocumentMetadata.IS_DOCUMENT_BLURRY} = :blurry",
            f"{DocumentMetadata.BLUR_ANALYSIS_FAILED} = :blurFailed",
            f"{DocumentMetadata.BLUR_LLM_CHECKED} = :blurLlm",
            f"{DocumentMetadata.IS_STANDARD_FORM} = :isStandardForm",
            f"{DocumentMetadata.AI_CONSENT_FLAG} = "
            f"if_not_exists({DocumentMetadata.AI_CONSENT_FLAG}, :aiConsent)",
            "#ttl = if_not_exists(#ttl, :ttl)",
        ]
        expr_values: dict[str, Any] = {
            ":originalFileName": data.original_file_name,
            ":originalFileNameLower": data.original_file_name.lower(),
            ":processStatus": data.process_status,
            ":now": now,
            ":pwProt": bool(data.is_password_protected),
            ":blurry": bool(data.is_document_blurry),
            ":blurFailed": bool(data.blur_analysis_failed),
            ":blurLlm": bool(data.blur_llm_checked),
            ":isStandardForm": bool(data.is_standard_form),
            ":aiConsent": bool(data.ai_consent_flag),
            ":ttl": get_ttl_epoch_in_days(data.ttl_days or TTLDefaults.DOCUMENT_METADATA_TTL_DAYS),
        }

        # Categories are free-form and optional: write the attribute only when
        # provided, leaving it absent otherwise (no sentinel to strip on read).
        if data.user_provided_document_category:
            expr_fields.append(f"{DocumentMetadata.USER_PROVIDED_DOCUMENT_CATEGORY} = :category")
            expr_values[":category"] = data.user_provided_document_category

        # Always create the per-method maps: every terminal write nests into them
        # (write_extract_method_response), and DynamoDB rejects a nested SET when
        # the parent map is absent.
        expr_fields.append(
            f"{DocumentMetadata.API_RESPONSES_BY_METHOD} = if_not_exists({DocumentMetadata.API_RESPONSES_BY_METHOD}, :emptyMap)"
        )
        expr_fields.append(
            f"{DocumentMetadata.DURATIONS_BY_METHOD} = if_not_exists({DocumentMetadata.DURATIONS_BY_METHOD}, :emptyMap)"
        )
        expr_values[":emptyMap"] = {}

        if data.matched_standard_form_id:
            expr_fields.append(
                f"{DocumentMetadata.PRECLASSIFICATION_MATCHED_STANDARD_FORM_ID} = :matchedSfId"
            )
            expr_values[":matchedSfId"] = data.matched_standard_form_id

        expr_fields.append(
            f"{DocumentMetadata.TOKENS_BY_MODEL} = if_not_exists({DocumentMetadata.TOKENS_BY_MODEL}, :emptyMap)"
        )
        expr_fields.append(
            f"{DocumentMetadata.ESTIMATED_COST} = if_not_exists({DocumentMetadata.ESTIMATED_COST}, :emptyMap)"
        )
        expr_fields.append(
            f"{DocumentMetadata.PAGES_BY_SERVICE} = if_not_exists({DocumentMetadata.PAGES_BY_SERVICE}, :emptyMap)"
        )
        expr_values[":emptyMap"] = {}

        # internal_api_response and pre_classification are handled by dedicated
        # paths below, so exclude them here - dumping them is dead work and would
        # needlessly re-serialize the nested objects.
        set_fields = data.model_dump(
            exclude_unset=True, exclude={"internal_api_response", "pre_classification"}
        )

        # Dynamically add optional fields that were explicitly set and have ddb metadata
        _apply_ddb_fields(data, set_fields, expr_fields, expr_values)

        # Pre-classification sub-model
        if data.pre_classification:
            pc_fields = data.pre_classification.model_dump(exclude_unset=True)
            _apply_ddb_fields(data.pre_classification, pc_fields, expr_fields, expr_values)

        update_expr = "SET " + ", ".join(expr_fields)
        _execute_ddb_update(
            data.object_key,
            update_expr,
            expr_values,
            expression_names={"#ttl": DocumentMetadata.TIME_TO_LIVE},
        )

        # finalize terminal statuses: enqueue metrics
        if data.process_status and ProcessStatus.is_classified(data.process_status):
            _send_record_to_metrics_queue(data.object_key)

    except Exception as e:
        logger.error(f"Failed to upsert DDB record for {data.object_key}: {e}")
        raise
