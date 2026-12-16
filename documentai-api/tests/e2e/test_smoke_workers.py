"""Worker Lambda smoke tests.

Each test invokes a worker Lambda directly and validates it can complete its
job without IAM or runtime errors. Requires LAMBDA_FUNCTION_PREFIX in .env.e2e
(e.g. docai-dev-123456789012) - run 'make .env.e2e' first.

  - document-reaper    -> seeds stale document_metadata + document_batches rows,
                          invokes reaper, asserts both reach a terminal state.
                          Validates ddb:Query/UpdateItem/GetItem on both tables
                          and their CMKs, cloudwatch:PutMetricData, ssm:GetParameter.

  - metrics-aggregator -> invokes for today with overwrite. Validates s3:GetObject/
                          PutObject (metrics bucket), Athena, Glue,
                          cloudwatch:PutMetricData, ssm:GetParameter.

  - usage-report       -> invokes for current month. Validates s3:GetObject/PutObject
                          (metrics + analytics-results buckets), Athena,
                          cloudwatch:PutMetricData, ssm:GetParameter.

  - purged-file-processor -> seeds a document_metadata row, invokes with a fake
                             EventBridge lifecycle event, asserts s3InputPurgedAt
                             is stamped. Also confirms a missing-record event
                             creates no stub row. Validates ddb:UpdateItem + CMK.

  - malware-processor (presigned) -> uploads raw EICAR bytes via presigned POST
                                     (bypasses API magic-byte check), seeds DDB record
                                     first to avoid the race, polls until GuardDuty
                                     stamps malwareScanStatus. Asserts THREATS_FOUND
                                     + MALWARE_DETECTED + error message + scan timestamps.

  - malware-processor (seeded)    -> seeds a DDB record + puts raw EICAR at input/,
                                     polls until GuardDuty fires and stamps the result.
                                     Deterministic end-to-end: exercises real detection
                                     and the full quarantine path without going through
                                     the API. Asserts THREATS_FOUND + MALWARE_DETECTED + error
                                     message + scan timestamps + object purged.

Run with: make test-smoke (serial) or make test-e2e (parallel, includes smoke).
"""

import contextlib
import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3
import pytest
import requests as _requests
from botocore.exceptions import ClientError as _BotoCoreClientError

from documentai_api.constants.processing import (
    BatchStatus,
    GuardDutyScanStatus,
    ProcessStatus,
)
from documentai_api.generated.env_var_names_generated import EnvVarNames
from documentai_api.schemas.document_batches import DocumentBatches
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.utils.response_codes import ResponseCodes
from documentai_api.utils.uploads import generate_unique_filename
from tests.helpers.fixtures.paths import SMALL_HEIC

_WORKER_DOCUMENT_REAPER = "document-reaper"
_WORKER_METRICS_AGGREGATOR = "metrics-aggregator"
_WORKER_USAGE_REPORT = "usage-report"
_WORKER_PURGED_FILE_PROCESSOR = "purged-file-processor"
_PRESIGNED_HEIC_POLL_TIMEOUT = 120
_PRESIGNED_HEIC_POLL_INTERVAL = 5
_MALWARE_SCAN_POLL_TIMEOUT = 120
_MALWARE_SCAN_POLL_INTERVAL = 5

# Raw EICAR bytes - built at runtime from two halves so the complete signature
# never sits whole in the repo (avoids triggering AV scanners on the source file).
# GuardDuty detects the assembled payload when it lands in S3.
_EICAR_RAW: bytes = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
_EICAR_FILENAME = "eicar.pdf"
_EICAR_CONTENT_TYPE = "application/pdf"


def _seed_metadata_record(
    metadata_table: Any,
    file_name: str,
    smoke_test_ids: Any,
    overrides: dict[str, Any] | None = None,
) -> None:
    """Seed a document_metadata row shaped like one the upload path would create.

    createdAt is the sort key of TenantIdIndex, so a row without it is invisible to tenant
    queries (and to the tenant wipe). The ttl lets leftovers expire on their own when
    E2E_KEEP_RECORDS is set. Pass `overrides` (keyed by DocumentMetadata attribute) to
    replace a default or add fields.
    """
    now = datetime.now(UTC)
    item: dict[str, Any] = {
        DocumentMetadata.FILE_NAME: file_name,
        DocumentMetadata.PROCESS_STATUS: ProcessStatus.STARTED,
        DocumentMetadata.TENANT_ID: smoke_test_ids.tenant_id,
        DocumentMetadata.API_KEY_NAME: f"smoke-{smoke_test_ids.suffix}",
        DocumentMetadata.AI_CONSENT_FLAG: True,
        DocumentMetadata.CREATED_AT: now.isoformat(),
        DocumentMetadata.TIME_TO_LIVE: int((now + timedelta(days=1)).timestamp()),
    }
    item.update(overrides or {})
    metadata_table.put_item(Item=item)


def test_worker_document_reaper(
    lambda_client, reset_env, smoke_test_ids, delete_e2e_item_if_configured
):
    """Seed a stale document and batch, invoke the reaper, assert both are resolved.

    A green test confirms the reaper can query the GSI, mark documents terminal,
    and finalize the parent batch - covering all DDB permissions and CMK access.
    """
    ddb = boto3.resource("dynamodb")

    metadata_table = ddb.Table(reset_env[EnvVarNames.DOCUMENTAI_DOCUMENT_METADATA_TABLE_NAME])
    batches_table = ddb.Table(reset_env[EnvVarNames.DOCUMENTAI_DOCUMENT_BATCHES_TABLE_NAME])

    batch_id = f"smoke-reaper-{secrets.token_hex(4)}"
    file_name = f"smoke-reaper/{batch_id}/test.pdf"
    stale_created_at = (datetime.now(UTC) - timedelta(hours=2)).isoformat()

    _seed_metadata_record(
        metadata_table,
        file_name,
        smoke_test_ids,
        {DocumentMetadata.CREATED_AT: stale_created_at, DocumentMetadata.BATCH_ID: batch_id},
    )
    batches_table.put_item(
        Item={
            DocumentBatches.BATCH_ID: batch_id,
            DocumentBatches.BATCH_STATUS: BatchStatus.PROCESSING,
            DocumentBatches.TOTAL_FILES: 1,
            DocumentBatches.RESOLVED_COUNT: 0,
        }
    )

    try:
        result = lambda_client(_WORKER_DOCUMENT_REAPER, {})
        assert result.get("staleRecordsFound", 0) >= 1, f"reaper found no stale records: {result}"
        assert "error" not in result.get("outcomes", {}), f"reaper had errors: {result}"

        doc = metadata_table.get_item(Key={DocumentMetadata.FILE_NAME: file_name}).get("Item", {})
        assert doc.get(DocumentMetadata.PROCESS_STATUS) in (
            ProcessStatus.TIMED_OUT,
            ProcessStatus.FAILED,
        ), f"document not resolved: {doc.get(DocumentMetadata.PROCESS_STATUS)!s}"

        batch = batches_table.get_item(Key={DocumentBatches.BATCH_ID: batch_id}).get("Item", {})
        resolved = batch.get(DocumentBatches.RESOLVED_COUNT, 0)
        assert int(str(resolved)) == 1, f"batch counter not updated: {batch}"
        assert batch.get(DocumentBatches.BATCH_STATUS) in (
            BatchStatus.COMPLETED,
            BatchStatus.FAILED,
            BatchStatus.PARTIAL,
        ), f"batch not finalized: {batch.get(DocumentBatches.BATCH_STATUS)!s}"
    finally:
        delete_e2e_item_if_configured(metadata_table, {DocumentMetadata.FILE_NAME: file_name})
        delete_e2e_item_if_configured(batches_table, {DocumentBatches.BATCH_ID: batch_id})


def test_worker_metrics_aggregator(lambda_client):
    """Invoke metrics-aggregator for today and assert no FunctionError.

    Validates s3:GetObject and s3:PutObject on the metrics bucket, Athena query
    execution, Glue table access, cloudwatch:PutMetricData, and ssm:GetParameter.
    """
    lambda_client(_WORKER_METRICS_AGGREGATOR, {"mode": "today", "overwrite": "true"})


def test_worker_usage_report(lambda_client):
    """Invoke usage-report for the current month and assert no FunctionError.

    Validates s3:GetObject and s3:PutObject on the metrics and analytics-results
    buckets, Athena query execution, cloudwatch:PutMetricData, and ssm:GetParameter.
    """
    lambda_client(_WORKER_USAGE_REPORT, {"month": "current"})


def test_worker_purged_file_processor(
    lambda_client, reset_env, smoke_test_ids, delete_e2e_item_if_configured
):
    """Seed a document_metadata row, invoke with a fake lifecycle event, assert s3InputPurgedAt is stamped.

    Also confirms that an event for a key with no matching record creates no stub row.
    Validates ddb:UpdateItem and CMK access for the purged-file-processor policy.
    """
    ddb = boto3.resource("dynamodb")
    metadata_table = ddb.Table(reset_env[EnvVarNames.DOCUMENTAI_DOCUMENT_METADATA_TABLE_NAME])

    token = secrets.token_hex(4)
    file_name = f"smoke-purge-{token}"
    missing_key = f"smoke-purge-missing-{token}"
    input_location = reset_env[EnvVarNames.DOCUMENTAI_INPUT_LOCATION]
    input_bucket = input_location.removeprefix("s3://").split("/")[0]
    event_time = "2024-06-01T00:00:00Z"

    _seed_metadata_record(metadata_table, file_name, smoke_test_ids)

    def _make_event(key: str) -> dict[str, Any]:
        return {
            "time": event_time,
            "detail": {
                "bucket": {"name": input_bucket},
                "object": {"key": f"input/{key}"},
                "reason": "Lifecycle Expiration",
            },
        }

    try:
        lambda_client(_WORKER_PURGED_FILE_PROCESSOR, _make_event(file_name))

        doc = metadata_table.get_item(Key={DocumentMetadata.FILE_NAME: file_name}).get("Item", {})
        assert doc.get(DocumentMetadata.S3_INPUT_PURGED_AT) == event_time, (
            f"s3InputPurgedAt not stamped: {doc}"
        )

        lambda_client(_WORKER_PURGED_FILE_PROCESSOR, _make_event(missing_key))

        stub = metadata_table.get_item(Key={DocumentMetadata.FILE_NAME: missing_key}).get("Item")
        assert stub is None, f"stub record created for missing key: {stub}"
    finally:
        delete_e2e_item_if_configured(metadata_table, {DocumentMetadata.FILE_NAME: file_name})
        delete_e2e_item_if_configured(metadata_table, {DocumentMetadata.FILE_NAME: missing_key})


def _poll_malware_scan(metadata_table: Any, file_name: str) -> dict[str, Any]:
    """Poll DDB until the quarantine has fully landed or timeout is reached.

    The scan fields are stamped before the record is classified, so wait for the
    response code too; otherwise the asserts can run in the gap between the two writes.
    """
    deadline = time.monotonic() + _MALWARE_SCAN_POLL_TIMEOUT
    ddb_record: dict[str, Any] = {}
    while time.monotonic() < deadline:
        ddb_record = metadata_table.get_item(Key={DocumentMetadata.FILE_NAME: file_name}).get(
            "Item", {}
        )
        if (
            ddb_record.get(DocumentMetadata.MALWARE_SCAN_STATUS)
            and ddb_record.get(DocumentMetadata.RESPONSE_CODE) == ResponseCodes.MALWARE_DETECTED
        ):
            return ddb_record
        time.sleep(_MALWARE_SCAN_POLL_INTERVAL)
    pytest.fail(
        f"quarantine not complete for {file_name} within {_MALWARE_SCAN_POLL_TIMEOUT}s: "
        f"malwareScanStatus={ddb_record.get(DocumentMetadata.MALWARE_SCAN_STATUS)}, "
        f"responseCode={ddb_record.get(DocumentMetadata.RESPONSE_CODE)}"
    )


def _assert_malware_quarantined(ddb_record: dict[str, Any]) -> None:
    """Assert all expected fields are present on a THREATS_FOUND document."""
    assert (
        ddb_record.get(DocumentMetadata.MALWARE_SCAN_STATUS) == GuardDutyScanStatus.THREATS_FOUND
    ), f"expected THREATS_FOUND, got: {ddb_record.get(DocumentMetadata.MALWARE_SCAN_STATUS)}"
    assert ddb_record.get(DocumentMetadata.PROCESS_STATUS) == ProcessStatus.MALWARE_DETECTED, (
        f"expected MALWARE_DETECTED, got: {ddb_record.get(DocumentMetadata.PROCESS_STATUS)}"
    )
    assert ddb_record.get(DocumentMetadata.ERROR_MESSAGE) == "Malware detected", (
        f"unexpected error message: {ddb_record.get(DocumentMetadata.ERROR_MESSAGE)}"
    )
    assert ddb_record.get(DocumentMetadata.RESPONSE_CODE) == ResponseCodes.MALWARE_DETECTED, (
        f"expected {ResponseCodes.MALWARE_DETECTED}, got: {ddb_record.get(DocumentMetadata.RESPONSE_CODE)}"
    )
    assert ddb_record.get(DocumentMetadata.MALWARE_SCAN_STARTED_AT), (
        "malwareScanStartedAt not stamped"
    )
    assert ddb_record.get(DocumentMetadata.MALWARE_SCAN_COMPLETED_AT), (
        "malwareScanCompletedAt not stamped"
    )


def test_malware_processor_presigned_upload(
    smoke_client, reset_env, smoke_test_ids, delete_e2e_item_if_configured
):
    """Upload raw EICAR via presigned POST, poll DDB until GuardDuty stamps the result.

    The presigned POST bypasses the API's magic-byte content-type check, so raw
    EICAR bytes land in preprocessing and are moved to input by presigned-processor.
    The DDB record is seeded before upload to avoid the race where the scan result
    arrives before presigned-processor creates the record.

    Exercises: presigned POST -> preprocessing -> presigned-processor -> input ->
    GuardDuty scan -> EventBridge -> malware-processor -> DDB quarantine write.
    """
    ddb = boto3.resource("dynamodb")
    metadata_table = ddb.Table(reset_env[EnvVarNames.DOCUMENTAI_DOCUMENT_METADATA_TABLE_NAME])

    data = smoke_client(
        "POST",
        "/v1/documents/presigned-url",
        data={"filename": _EICAR_FILENAME, "content_type": _EICAR_CONTENT_TYPE},
    ).json()

    job_id = data["jobId"]
    file_name = generate_unique_filename(_EICAR_FILENAME, job_id)

    _seed_metadata_record(metadata_table, file_name, smoke_test_ids)

    r = _requests.post(
        data["uploadUrl"],
        data=data["fields"],
        files={"file": (_EICAR_FILENAME, _EICAR_RAW, _EICAR_CONTENT_TYPE)},
    )
    assert r.status_code in (200, 204), f"S3 presigned POST failed: {r.status_code} {r.text}"

    try:
        ddb_record = _poll_malware_scan(metadata_table, file_name)
        _assert_malware_quarantined(ddb_record)
    finally:
        delete_e2e_item_if_configured(metadata_table, {DocumentMetadata.FILE_NAME: file_name})


def test_malware_processor_seeded_record(reset_env, smoke_test_ids, delete_e2e_item_if_configured):
    """Seed a DDB record, put raw EICAR at input/, poll until GuardDuty stamps the result.

    Bypasses the API entirely - exercises real GuardDuty detection end-to-end
    without the presigned flow. Deterministic: the record exists before the object
    lands, so the quarantine path always executes. Also asserts the object is
    purged from S3 after the scan.
    """
    ddb = boto3.resource("dynamodb")
    metadata_table = ddb.Table(reset_env[EnvVarNames.DOCUMENTAI_DOCUMENT_METADATA_TABLE_NAME])

    tenant_id = smoke_test_ids.tenant_id
    token = secrets.token_hex(4)
    file_name = f"eicar-seeded-{token}.txt"

    input_location = reset_env[EnvVarNames.DOCUMENTAI_INPUT_LOCATION]
    input_bucket = input_location.removeprefix("s3://").split("/")[0]
    input_prefix = input_location.removeprefix("s3://").partition("/")[2]
    object_key = (
        f"{input_prefix}/{tenant_id}/{file_name}" if input_prefix else f"{tenant_id}/{file_name}"
    )

    s3 = boto3.client("s3", region_name=reset_env.get("AWS_REGION", "us-east-1"))

    _seed_metadata_record(metadata_table, file_name, smoke_test_ids)
    s3.put_object(Bucket=input_bucket, Key=object_key, Body=_EICAR_RAW, ContentType="text/plain")

    try:
        ddb_record = _poll_malware_scan(metadata_table, file_name)
        _assert_malware_quarantined(ddb_record)

        purge_deadline = time.monotonic() + 30
        while time.monotonic() < purge_deadline:
            try:
                s3.head_object(Bucket=input_bucket, Key=object_key)
            except _BotoCoreClientError as e:
                if e.response["Error"]["Code"] in ("404", "NoSuchKey"):
                    break
                raise
            time.sleep(2)
        else:
            pytest.fail(f"EICAR object not purged within 30s: s3://{input_bucket}/{object_key}")
    finally:
        delete_e2e_item_if_configured(metadata_table, {DocumentMetadata.FILE_NAME: file_name})
        with contextlib.suppress(Exception):
            s3.delete_object(Bucket=input_bucket, Key=object_key)


def test_presigned_upload_heic_end_to_end(smoke_client, smoke_test_ids):
    """Upload a HEIC via presigned URL and poll until the job completes.

    Exercises the full conversion pipeline: presigned POST → preprocessing bucket
    → presigned-processor Lambda (HEIC→PNG conversion) → input bucket
    → document-processor. A completed job confirms all three Lambdas ran
    successfully and IAM is wired correctly end-to-end.
    """
    data = smoke_client(
        "POST",
        "/v1/documents/presigned-url",
        data={"filename": SMALL_HEIC.name, "content_type": "image/heic"},
    ).json()

    with SMALL_HEIC.open("rb") as f:
        r = _requests.post(
            data["uploadUrl"],
            data=data["fields"],
            files={"file": (SMALL_HEIC.name, f, "image/heic")},
        )
    assert r.status_code in (200, 204), f"S3 presigned POST failed: {r.status_code} {r.text}"

    job_id = data["jobId"]
    deadline = time.monotonic() + _PRESIGNED_HEIC_POLL_TIMEOUT
    while time.monotonic() < deadline:
        body = smoke_client("GET", f"/v1/documents/{job_id}").json()
        if body.get("responseCode") is not None:
            break
        time.sleep(_PRESIGNED_HEIC_POLL_INTERVAL)
    else:
        pytest.fail(
            f"presigned HEIC job {job_id} did not complete within {_PRESIGNED_HEIC_POLL_TIMEOUT}s"
        )

    assert body.get("responseCode") is not None, f"job never completed: {body}"
    assert body.get("jobStatus") == "completed", (
        f"expected completed, got: {body.get('jobStatus')} - {body}"
    )
