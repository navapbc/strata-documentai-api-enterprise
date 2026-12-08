"""Worker Lambda smoke tests.

Each test invokes a worker Lambda directly and validates it can complete its
job without IAM or runtime errors. Requires LAMBDA_FUNCTION_PREFIX in .env.e2e
(e.g. docai-dev-123456789012) — run 'make .env.e2e' first.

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

Run with: make test-smoke (serial) or make test-e2e (parallel, includes smoke).
"""

import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3
import pytest
import requests as _requests

from documentai_api.constants.processing import (
    BatchStatus,
    ProcessStatus,
)
from documentai_api.generated.env_var_names_generated import EnvVarNames
from documentai_api.schemas.document_batches import DocumentBatches
from documentai_api.schemas.document_metadata import DocumentMetadata
from tests.helpers.fixtures.paths import SMALL_HEIC

_WORKER_DOCUMENT_REAPER = "document-reaper"
_WORKER_METRICS_AGGREGATOR = "metrics-aggregator"
_WORKER_USAGE_REPORT = "usage-report"
_WORKER_PURGED_FILE_PROCESSOR = "purged-file-processor"
_PRESIGNED_HEIC_POLL_TIMEOUT = 120
_PRESIGNED_HEIC_POLL_INTERVAL = 5


def test_worker_document_reaper(lambda_client, reset_env):
    """Seed a stale document and batch, invoke the reaper, assert both are resolved.

    A green test confirms the reaper can query the GSI, mark documents terminal,
    and finalize the parent batch — covering all DDB permissions and CMK access.
    """
    ddb = boto3.resource("dynamodb")

    metadata_table = ddb.Table(reset_env[EnvVarNames.DOCUMENTAI_DOCUMENT_METADATA_TABLE_NAME])
    batches_table = ddb.Table(reset_env[EnvVarNames.DOCUMENTAI_DOCUMENT_BATCHES_TABLE_NAME])

    batch_id = f"smoke-reaper-{secrets.token_hex(4)}"
    file_name = f"smoke-reaper/{batch_id}/test.pdf"
    stale_created_at = (datetime.now(UTC) - timedelta(hours=2)).isoformat()

    metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: file_name,
            DocumentMetadata.PROCESS_STATUS: ProcessStatus.STARTED,
            DocumentMetadata.CREATED_AT: stale_created_at,
            DocumentMetadata.BATCH_ID: batch_id,
        }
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
        metadata_table.delete_item(Key={DocumentMetadata.FILE_NAME: file_name})
        batches_table.delete_item(Key={DocumentBatches.BATCH_ID: batch_id})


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


def test_worker_purged_file_processor(lambda_client, reset_env):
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

    metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: file_name,
            DocumentMetadata.PROCESS_STATUS: ProcessStatus.STARTED,
        }
    )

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
        metadata_table.delete_item(Key={DocumentMetadata.FILE_NAME: file_name})
        metadata_table.delete_item(Key={DocumentMetadata.FILE_NAME: missing_key})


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
        f"expected completed, got: {body.get('jobStatus')} — {body}"
    )
