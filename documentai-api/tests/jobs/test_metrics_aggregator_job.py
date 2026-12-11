"""Tests for metrics_aggregator."""

import json
import logging
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from documentai_api.constants.metrics import (
    METRICS_AGG_DDB_DAILY_S3_PREFIX,
    METRICS_AGG_DDB_MONTHLY_S3_PREFIX,
)
from documentai_api.jobs.metrics_aggregator.main import (
    _aggregate_monthly,
    _aggregate_records,
    _build_deduplication_query,
    _check_if_previously_aggregated,
    _get_athena_results,
    _get_daily_stats_for_month,
    _initialize_stats,
    _process_record,
    _write_aggregated_stats,
    main,
)


def create_record(
    status: str = "success",
    created_at: str = "2026-02-20T10:00:00Z",
    classification: str = "W2",
    total_time: float | None = None,
    bda_time: float | None = None,
    tenant_id: str | None = "test-tenant-id",
) -> dict[str, Any]:
    """Factory function to create test records with defaults."""
    record = {
        "file_name": "test.pdf",
        "process_status": status,
        "created_at": created_at,
        "bda_matched_document_class": classification,
        "tenant_id": tenant_id,
    }
    if total_time:
        record["total_processing_time_seconds"] = str(total_time)
    if bda_time:
        record["bda_processing_time_seconds"] = str(bda_time)
    return record


def create_daily_stats(
    s3_client: Any, date: str, total_records: int = 5, tenant_id: str | None = None
) -> dict[str, Any]:
    """Factory function to create daily stats in S3.

    When tenant_id is given, writes to the tenant-scoped daily path; otherwise
    writes to the global daily path.
    """
    bda_wait_time_avg = 2.4
    bda_processing_time_avg = 30.0
    total_processing_time_avg = bda_wait_time_avg + bda_processing_time_avg

    stats = {
        "date": date,
        "total_records": total_records,
        "total_bda_invocations": total_records - 2,
        "total_extraction_invocations": total_records - 2,
        "by_status": {"success": total_records - 1, "failed": 1},
        "by_classification": {"W2": total_records},
        "by_response_code": {"200": total_records},
        "by_hour": {"10": total_records},
        "timing_stats": {
            "total_processing_time_avg": total_processing_time_avg,
            "total_processing_time_sum": total_processing_time_avg * total_records,
            "total_processing_time_count": total_records,
            "bda_processing_time_avg": bda_processing_time_avg,
            "bda_processing_time_sum": bda_processing_time_avg * total_records,
            "bda_processing_time_count": total_records,
            "bda_wait_time_avg": bda_wait_time_avg,
            "bda_wait_time_sum": bda_wait_time_avg * total_records,
            "bda_wait_time_count": total_records,
        },
    }

    if tenant_id:
        key = f"{METRICS_AGG_DDB_DAILY_S3_PREFIX}={date}/tenant={tenant_id}/stats.json"
    else:
        key = f"{METRICS_AGG_DDB_DAILY_S3_PREFIX}={date}/stats.json"

    s3_client.put_object(
        Bucket="test-bucket",
        Key=key,
        Body=json.dumps(stats),
    )
    return stats


def create_aggregated_stats(date: str = "2026-02-20", total_records: int = 10) -> dict[str, Any]:
    """Factory function to create aggregated stats structure."""
    bda_wait_time_avg = 2.4
    bda_processing_time_avg = 30.0
    total_processing_time_avg = bda_wait_time_avg + bda_processing_time_avg

    return {
        "date": date,
        "total_records": total_records,
        "total_bda_invocations": total_records - 2,
        "total_extraction_invocations": total_records - 2,
        "by_status": {"success": total_records - 2, "failed": 2},
        "by_classification": {"W2": total_records},
        "by_response_code": {"000": total_records},
        "by_hour": {"10": total_records},
        "timing_stats": {
            "total_processing_time_avg": total_processing_time_avg,
            "total_processing_time_sum": total_processing_time_avg * total_records,
            "total_processing_time_count": total_records,
            "bda_processing_time_avg": bda_processing_time_avg,
            "bda_processing_time_sum": bda_processing_time_avg * total_records,
            "bda_processing_time_count": total_records,
            "bda_wait_time_avg": bda_wait_time_avg,
            "bda_wait_time_sum": bda_wait_time_avg * total_records,
            "bda_wait_time_count": total_records,
        },
    }


def test_build_deduplication_query():
    """Test SQL query generation."""
    query = _build_deduplication_query("test_db", "test_table", "2026-02-20")

    assert "test_db.test_table" in query
    assert "date = '2026-02-20'" in query
    assert "ROW_NUMBER() OVER" in query
    assert "PARTITION BY file_name" in query
    assert "ORDER BY updated_at DESC" in query
    assert "WHERE rn = 1" in query


def test_aggregate_records_empty():
    """Test aggregation with no records returns only __global__ key."""
    result = _aggregate_records([], "2026-02-20")

    assert set(result.keys()) == {"__global__"}
    stats = result["__global__"]

    assert stats["date"] == "2026-02-20"
    assert stats["total_records"] == 0
    assert stats["by_status"] == {}
    assert stats["by_hour"] == {}
    assert stats["by_classification"] == {}
    assert stats["by_response_code"] == {}
    assert stats["timing_stats"] == {
        "total_processing_time_avg": 0,
        "total_processing_time_sum": 0,
        "total_processing_time_count": 0,
        "bda_processing_time_avg": 0,
        "bda_processing_time_sum": 0,
        "bda_processing_time_count": 0,
        "bda_wait_time_avg": 0,
        "bda_wait_time_sum": 0,
        "bda_wait_time_count": 0,
    }


def test_main_no_records_skips_write(s3_client, s3_bucket, mock_metrics_aggregator_env):
    """Test that main skips writing stats when Athena returns zero records."""
    mock_results = mock_metrics_aggregator_env["mock_results"]
    mock_results.return_value = []

    result = main("2026-02-20", overwrite=True)

    assert result["statusCode"] == 200
    assert result["recordsProcessed"] == 0
    assert result["message"] == "No records found, skipping aggregation"

    # verify no stats file was written to S3
    objects = s3_client.list_objects_v2(Bucket="test-bucket")
    assert objects.get("KeyCount", 0) == 0


def test_aggregate_records_single_record():
    """Test aggregation with one record."""
    record = create_record(
        status="success",
        created_at="2026-02-20T10:30:00Z",
        classification="W2",
        total_time=5.5,
        bda_time=3.2,
    )

    stats = _aggregate_records([record], "2026-02-20")
    global_stats = stats["__global__"]
    tenant_stats = stats["test-tenant-id"]

    # Global stats
    assert global_stats["total_records"] == 1
    assert global_stats["by_status"]["success"] == 1
    assert global_stats["by_hour"]["10"] == 1
    assert global_stats["by_classification"]["W2"] == 1
    assert global_stats["timing_stats"]["total_processing_time_sum"] == 5.5
    assert global_stats["timing_stats"]["total_processing_time_count"] == 1
    assert global_stats["timing_stats"]["bda_processing_time_sum"] == 3.2
    assert global_stats["timing_stats"]["bda_processing_time_count"] == 1

    # Tenant stats match global for single-tenant record
    assert tenant_stats["total_records"] == 1
    assert tenant_stats["by_status"]["success"] == 1


def test_aggregate_records_multiple_records():
    """Test aggregation with multiple records."""
    records = [
        create_record(status="success", created_at="2026-02-20T10:00:00Z", total_time=5.0),
        create_record(status="success", created_at="2026-02-20T10:30:00Z", total_time=3.0),
        create_record(status="failed", created_at="2026-02-20T11:00:00Z", classification="1099"),
    ]

    stats = _aggregate_records(records, "2026-02-20")["__global__"]

    assert stats["total_records"] == 3
    assert stats["by_status"]["success"] == 2
    assert stats["by_status"]["failed"] == 1
    assert stats["by_hour"]["10"] == 2
    assert stats["by_hour"]["11"] == 1
    assert stats["by_classification"]["W2"] == 2
    assert stats["by_classification"]["1099"] == 1
    assert stats["timing_stats"]["total_processing_time_sum"] == 8.0
    assert stats["timing_stats"]["total_processing_time_count"] == 2


def test_aggregate_records_multi_tenant():
    """Test aggregation groups records by tenant and produces correct global + per-tenant stats."""
    records = [
        create_record(status="success", tenant_id="tenant-a", total_time=5.0),
        create_record(status="success", tenant_id="tenant-a", total_time=3.0),
        create_record(status="failed", tenant_id="tenant-b", total_time=4.0),
    ]

    result = _aggregate_records(records, "2026-02-20")

    assert set(result.keys()) == {"__global__", "tenant-a", "tenant-b"}

    # Global has all 3
    assert result["__global__"]["total_records"] == 3
    assert result["__global__"]["by_status"]["success"] == 2
    assert result["__global__"]["by_status"]["failed"] == 1

    # Tenant A has 2
    assert result["tenant-a"]["total_records"] == 2
    assert result["tenant-a"]["by_status"]["success"] == 2

    # Tenant B has 1
    assert result["tenant-b"]["total_records"] == 1
    assert result["tenant-b"]["by_status"]["failed"] == 1


def test_aggregate_records_missing_tenant_uses_unknown():
    """Records without tenant_id are grouped under __unknown__."""
    records = [
        create_record(status="success", tenant_id=None),
    ]

    result = _aggregate_records(records, "2026-02-20")

    assert "__unknown__" in result
    assert result["__unknown__"]["total_records"] == 1
    assert result["__global__"]["total_records"] == 1


def test_check_if_previously_aggregated(s3_client, s3_bucket):
    """Test checking for existing aggregation."""
    # create the aggregated stats file
    s3_client.put_object(
        Bucket="test-bucket",
        Key=f"{METRICS_AGG_DDB_DAILY_S3_PREFIX}=2026-02-20/stats.json",
        Body=b'{"date": "2026-02-20"}',
    )

    result = _check_if_previously_aggregated("test-bucket", "2026-02-20")

    assert result is True


def test_check_if_previously_aggregated_not_exists(s3_client, s3_bucket):
    """Test checking for non-existent aggregation."""
    result = _check_if_previously_aggregated("test-bucket", "2026-02-20")

    assert result is False


def test_check_if_previously_aggregated_reraises_non_404(s3_client, s3_bucket):
    """Test that non-404 S3 errors are re-raised rather than swallowed."""
    error_response = {"Error": {"Code": "AccessDenied", "Message": "Access Denied"}}
    mock_s3 = MagicMock()
    mock_s3.head_object.side_effect = ClientError(error_response, "HeadObject")  # type: ignore[arg-type]

    with (
        patch(
            "documentai_api.jobs.metrics_aggregator.main.AWSClientFactory.get_s3_client",
            return_value=mock_s3,
        ),
        pytest.raises(ClientError) as exc_info,
    ):
        _check_if_previously_aggregated("test-bucket", "2026-02-20")

    assert exc_info.value.response["Error"]["Code"] == "AccessDenied"


def test_write_aggregated_stats(s3_client, s3_bucket):
    """Test writing aggregated stats to S3."""
    global_stats = create_aggregated_stats()
    tenant_stats = create_aggregated_stats(total_records=5)
    stats_by_tenant = {
        "__global__": global_stats,
        "test-tenant-id": tenant_stats,
    }

    s3_key = _write_aggregated_stats("test-bucket", stats_by_tenant, "2026-02-20")

    assert s3_key == f"{METRICS_AGG_DDB_DAILY_S3_PREFIX}=2026-02-20/stats.json"

    # verify global file was written
    obj = s3_client.get_object(Bucket="test-bucket", Key=s3_key)
    content = obj["Body"].read().decode()
    assert "2026-02-20" in content
    assert "total_records" in content

    # verify tenant file was written
    tenant_key = f"{METRICS_AGG_DDB_DAILY_S3_PREFIX}=2026-02-20/tenant=test-tenant-id/stats.json"
    obj = s3_client.get_object(Bucket="test-bucket", Key=tenant_key)
    content = obj["Body"].read().decode()
    assert "total_records" in content


def test_get_daily_stats_for_month_empty(s3_client, s3_bucket):
    """Test reading daily stats when none exist."""
    daily_stats = _get_daily_stats_for_month("test-bucket", "2026-02")

    assert daily_stats == {}


def test_get_daily_stats_for_month_multiple_days(s3_client, s3_bucket):
    """Test reading daily stats for multiple days, grouped by tenant."""
    create_daily_stats(s3_client, "2026-02-01", total_records=10)
    create_daily_stats(s3_client, "2026-02-02", total_records=15)
    create_daily_stats(s3_client, "2026-02-03", total_records=12)
    create_daily_stats(s3_client, "2026-02-01", total_records=4, tenant_id="tenant-a")
    create_daily_stats(s3_client, "2026-02-02", total_records=6, tenant_id="tenant-a")

    daily_stats = _get_daily_stats_for_month("test-bucket", "2026-02")

    assert set(daily_stats.keys()) == {"__global__", "tenant-a"}
    assert len(daily_stats["__global__"]) == 3
    assert len(daily_stats["tenant-a"]) == 2
    assert all(
        stat["date"].startswith("2026-02") for stats in daily_stats.values() for stat in stats
    )


def test_aggregate_monthly_no_daily_stats(s3_client, s3_bucket):
    """Test monthly aggregation when no daily stats exist."""
    result = _aggregate_monthly("test-bucket", "2026-02")

    assert result is None


def test_aggregate_monthly_success(s3_client, s3_bucket):
    """Test successful monthly aggregation."""
    create_daily_stats(s3_client, "2026-02-01", total_records=10)
    create_daily_stats(s3_client, "2026-02-02", total_records=15)
    create_daily_stats(s3_client, "2026-02-03", total_records=12)

    result = _aggregate_monthly("test-bucket", "2026-02")

    assert result is not None
    assert result["month"] == "2026-02"
    assert result["daysProcessed"] == 3
    assert "outputLocation" in result
    assert "month=2026-02" in result["outputLocation"]

    # verify monthly stats were written
    obj = s3_client.get_object(
        Bucket="test-bucket", Key=f"{METRICS_AGG_DDB_MONTHLY_S3_PREFIX}=2026-02/stats.json"
    )
    monthly_stats = json.loads(obj["Body"].read().decode())

    assert monthly_stats["month"] == "2026-02"
    assert monthly_stats["total_records"] == 37  # 10 + 15 + 12
    assert monthly_stats["total_bda_invocations"] == 31  # (10-2) + (15-2) + (12-2)
    assert monthly_stats["total_extraction_invocations"] == 31


def test_aggregate_monthly_multi_tenant(s3_client, s3_bucket):
    """Test monthly aggregation writes a per-tenant file alongside the global one."""
    # global daily stats
    create_daily_stats(s3_client, "2026-02-01", total_records=10)
    create_daily_stats(s3_client, "2026-02-02", total_records=15)
    # tenant-scoped daily stats (3 days)
    create_daily_stats(s3_client, "2026-02-01", total_records=4, tenant_id="tenant-a")
    create_daily_stats(s3_client, "2026-02-02", total_records=6, tenant_id="tenant-a")
    create_daily_stats(s3_client, "2026-02-03", total_records=8, tenant_id="tenant-a")

    result = _aggregate_monthly("test-bucket", "2026-02")

    assert result is not None
    assert result["month"] == "2026-02"
    # daysProcessed reflects the tenant with the most days
    assert result["daysProcessed"] == 3
    # outputLocation always points at the global monthly file
    assert result["outputLocation"].endswith(
        f"{METRICS_AGG_DDB_MONTHLY_S3_PREFIX}=2026-02/stats.json"
    )

    # global monthly stats
    obj = s3_client.get_object(
        Bucket="test-bucket", Key=f"{METRICS_AGG_DDB_MONTHLY_S3_PREFIX}=2026-02/stats.json"
    )
    global_monthly = json.loads(obj["Body"].read().decode())
    assert global_monthly["month"] == "2026-02"
    assert global_monthly["total_records"] == 25  # 10 + 15

    # per-tenant monthly stats
    obj = s3_client.get_object(
        Bucket="test-bucket",
        Key=f"{METRICS_AGG_DDB_MONTHLY_S3_PREFIX}=2026-02/tenant=tenant-a/stats.json",
    )
    tenant_monthly = json.loads(obj["Body"].read().decode())
    assert tenant_monthly["month"] == "2026-02"
    assert tenant_monthly["total_records"] == 18  # 4 + 6 + 8


def test_main_already_aggregated(s3_client, s3_bucket):
    """Test main skips daily aggregation when already aggregated but still returns stats."""
    existing_stats = create_aggregated_stats(date="2026-02-20", total_records=10)
    s3_client.put_object(
        Bucket="test-bucket",
        Key=f"{METRICS_AGG_DDB_DAILY_S3_PREFIX}=2026-02-20/stats.json",
        Body=json.dumps(existing_stats).encode(),
    )

    with patch.dict("os.environ", {"DDB_EXPORT_BUCKET_NAME": "test-bucket"}):
        result = main("2026-02-20", overwrite=False)

    assert result["statusCode"] == 200
    assert result["message"] == "Already aggregated"
    assert "2026-02-20" in result["outputLocation"]
    assert result["recordsProcessed"] == 10
    assert "monthlyAggregations" in result


def test_main_already_aggregated_still_runs_monthly(
    s3_client, s3_bucket, mock_metrics_aggregator_env
):
    """Test monthly rollup still runs when daily aggregation is skipped."""
    # pre-existing daily stats for two days
    create_daily_stats(s3_client, "2026-02-19", total_records=8)
    create_daily_stats(s3_client, "2026-02-20", total_records=10)

    # mark the 20th as already aggregated with a full stats shape
    existing_stats = create_aggregated_stats(date="2026-02-20", total_records=10)
    s3_client.put_object(
        Bucket="test-bucket",
        Key=f"{METRICS_AGG_DDB_DAILY_S3_PREFIX}=2026-02-20/stats.json",
        Body=json.dumps(existing_stats).encode(),
    )

    result = main("2026-02-20", overwrite=False)

    assert result["message"] == "Already aggregated"
    assert len(result["monthlyAggregations"]) == 1
    assert result["monthlyAggregations"][0]["month"] == "2026-02"
    assert result["monthlyAggregations"][0]["daysProcessed"] == 2


def test_get_athena_results_timeout():
    """Test that Athena polling raises after timeout rather than looping forever."""
    mock_athena = MagicMock()
    mock_athena.get_query_execution.return_value = {
        "QueryExecution": {"Status": {"State": "RUNNING"}}
    }

    with (
        patch(
            "documentai_api.jobs.metrics_aggregator.main.AWSClientFactory.get_athena_client",
            return_value=mock_athena,
        ),
        patch("documentai_api.jobs.metrics_aggregator.main.ATHENA_QUERY_TIMEOUT_SECONDS", 3),
        patch("documentai_api.jobs.metrics_aggregator.main.time.sleep"),
        pytest.raises(Exception, match="did not complete within"),
    ):
        _get_athena_results("fake-execution-id")


def test_process_record_logs_warning_for_invalid_timing(caplog):
    """Test that records with unparseable timing values emit warnings and skip those fields."""
    record = {
        "file_name": "bad-record.pdf",
        "process_status": "success",
        "created_at": "2026-02-20T10:00:00Z",
        "total_processing_time_seconds": "not-a-number",
        "bda_processing_time_seconds": "also-bad",
        "bda_wait_time_seconds": "also-invalid",
    }
    stats: dict[str, Any] = {
        "total_records": 0,
        "by_status": {},
        "by_classification": {},
        "by_response_code": {},
        "by_file_type": {},
        "by_user_category": {},
        "by_upload_method": {},
        "by_hour": {},
        "timing_stats": {
            "total_processing_time_sum": 0,
            "total_processing_time_count": 0,
            "bda_processing_time_sum": 0,
            "bda_processing_time_count": 0,
            "bda_wait_time_sum": 0,
            "bda_wait_time_count": 0,
        },
    }

    with (
        patch.object(
            logging.getLogger("documentai_api.jobs.metrics_aggregator.main"), "propagate", True
        ),
        caplog.at_level(logging.WARNING, logger="documentai_api.jobs.metrics_aggregator.main"),
    ):
        _process_record(record, stats)

    warning_messages = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    assert any("total_processing_time_seconds" in msg for msg in warning_messages)
    assert any("processing time" in msg for msg in warning_messages)
    assert any("wait time" in msg for msg in warning_messages)
    assert stats["timing_stats"]["total_processing_time_count"] == 0
    assert stats["timing_stats"]["bda_processing_time_count"] == 0
    assert stats["timing_stats"]["bda_wait_time_count"] == 0


@mock_aws
@pytest.mark.parametrize(
    ("overwrite", "should_skip"),
    [
        (False, True),  # normal run - skips aggregation if exists
        (True, False),  # overwrite - processes aggregation even if exists
    ],
)
def test_main_success(s3_client, s3_bucket, mock_metrics_aggregator_env, overwrite, should_skip):
    """Test successful aggregation with and without overwrite."""
    # create existing aggregation with full stats shape so _build_summary doesn't blow up
    existing_stats = create_aggregated_stats(date="2026-02-20", total_records=10)
    s3_client.put_object(
        Bucket="test-bucket",
        Key=f"{METRICS_AGG_DDB_DAILY_S3_PREFIX}=2026-02-20/stats.json",
        Body=json.dumps(existing_stats).encode(),
    )

    mock_athena = mock_metrics_aggregator_env["mock_athena"]
    mock_results = mock_metrics_aggregator_env["mock_results"]
    mock_results.return_value = [
        {"process_status": "success", "created_at": "2026-02-20T10:00:00Z"}
    ]

    result = main("2026-02-20", overwrite=overwrite)

    if should_skip:
        # should skip and not call athena
        mock_athena.assert_not_called()
        assert result["message"] == "Already aggregated"
    else:
        # should process and call athena
        mock_athena.assert_called_once()
        assert result["recordsProcessed"] == 1

    assert result["statusCode"] == 200
    assert result["date"] == "2026-02-20"


def test_main_with_monthly_aggregation(s3_client, s3_bucket, mock_metrics_aggregator_env):
    """Test main function includes monthly aggregation."""
    mock_results = mock_metrics_aggregator_env["mock_results"]
    mock_results.return_value = [
        {"process_status": "success", "created_at": "2026-02-03T10:00:00Z"}
    ]

    create_daily_stats(s3_client, "2026-02-01", total_records=5)
    create_daily_stats(s3_client, "2026-02-02", total_records=5)
    create_daily_stats(s3_client, "2026-02-03", total_records=5)
    result = main("2026-02-03", overwrite=True)

    assert result["statusCode"] == 200
    assert result["date"] == "2026-02-03"
    assert "monthlyAggregations" in result
    assert len(result["monthlyAggregations"]) == 1
    assert result["monthlyAggregations"][0]["month"] == "2026-02"
    assert result["monthlyAggregations"][0]["daysProcessed"] == 3


def test_main_multi_tenant_daily_and_monthly(s3_client, s3_bucket, mock_metrics_aggregator_env):
    """End-to-end: multi-tenant Athena rows flow through main() to tenant-scoped daily AND monthly S3 files.

    main() always runs the monthly rollup after the daily write, so a single run
    pins the full pipeline: _aggregate_records grouping -> daily writer keys ->
    monthly reader parsing -> monthly writer keys, for both global and per-tenant.
    """
    mock_results = mock_metrics_aggregator_env["mock_results"]
    mock_results.return_value = [
        create_record(tenant_id="tenant-a", created_at="2026-02-15T10:00:00Z"),
        create_record(tenant_id="tenant-a", created_at="2026-02-15T11:00:00Z"),
        create_record(tenant_id="tenant-b", created_at="2026-02-15T12:00:00Z"),
    ]

    result = main("2026-02-15", overwrite=True)

    assert result["statusCode"] == 200
    assert result["recordsProcessed"] == 3

    def read(key: str) -> dict[str, Any]:
        return json.loads(
            s3_client.get_object(Bucket="test-bucket", Key=key)["Body"].read().decode()
        )

    # daily files: global + one per tenant
    assert read(f"{METRICS_AGG_DDB_DAILY_S3_PREFIX}=2026-02-15/stats.json")["total_records"] == 3
    assert (
        read(f"{METRICS_AGG_DDB_DAILY_S3_PREFIX}=2026-02-15/tenant=tenant-a/stats.json")[
            "total_records"
        ]
        == 2
    )
    assert (
        read(f"{METRICS_AGG_DDB_DAILY_S3_PREFIX}=2026-02-15/tenant=tenant-b/stats.json")[
            "total_records"
        ]
        == 1
    )

    # monthly rollup: global + one per tenant
    global_monthly = read(f"{METRICS_AGG_DDB_MONTHLY_S3_PREFIX}=2026-02/stats.json")
    assert global_monthly["month"] == "2026-02"
    assert global_monthly["total_records"] == 3
    assert (
        read(f"{METRICS_AGG_DDB_MONTHLY_S3_PREFIX}=2026-02/tenant=tenant-a/stats.json")[
            "total_records"
        ]
        == 2
    )
    assert (
        read(f"{METRICS_AGG_DDB_MONTHLY_S3_PREFIX}=2026-02/tenant=tenant-b/stats.json")[
            "total_records"
        ]
        == 1
    )


@mock_aws
def test_main_first_day_of_month(s3_client, s3_bucket, mock_metrics_aggregator_env):
    """Test main function on first day of month finalizes previous month."""
    mock_results = mock_metrics_aggregator_env["mock_results"]
    mock_results.return_value = [
        {"process_status": "success", "created_at": "2026-02-01T10:00:00Z"}
    ]

    create_daily_stats(s3_client, "2026-01-30", total_records=5)
    create_daily_stats(s3_client, "2026-01-31", total_records=5)

    result = main("2026-02-01", overwrite=False)

    assert result["statusCode"] == 200
    assert "monthlyAggregations" in result
    # should have both current month (february) and previous month (january)
    assert len(result["monthlyAggregations"]) == 2
    months = [agg["month"] for agg in result["monthlyAggregations"]]
    assert "2026-02" in months
    assert "2026-01" in months


def test_aggregate_records_counts_textract_in_extraction_invocations():
    """Textract records increment total_extraction_invocations but not total_bda_invocations."""
    stats = _initialize_stats("2026-02-20")
    records = [
        {
            "file_name": "a.pdf",
            "process_status": "success",
            "created_at": "2026-02-20T10:00:00Z",
            "bda_invocation_arn": "arn:aws:bedrock:us-east-1:123:invocation/abc",
        },
        {
            "file_name": "b.pdf",
            "process_status": "success",
            "created_at": "2026-02-20T10:00:00Z",
            "extraction_method": "textract",
        },
        {"file_name": "c.pdf", "process_status": "failed", "created_at": "2026-02-20T10:00:00Z"},
    ]
    for record in records:
        _process_record(record, stats)

    assert stats["total_bda_invocations"] == 1
    assert stats["total_textract_extractions"] == 1
    assert stats["total_extraction_invocations"] == 2


def test_process_record_usage_stats():
    """Test _process_record accumulates usage_stats fields including both token legs."""
    stats = _initialize_stats("2026-02-20")
    record = {
        "file_name": "test.pdf",
        "process_status": "success",
        "created_at": "2026-02-20T10:00:00Z",
        "bda_invocation_arn": "arn:aws:bedrock:us-east-1:123:invocation/abc",
        "file_size_bytes": "1500000",
        "pages_detected": "3",
        "pages_sent_to_bda": "2",
        "tokens_by_model": {
            "nova-lite#preclassification#x#in": "1000",
            "nova-lite#preclassification#x#out": "50",
            "nova-lite#crop#y#in": "800",
            "nova-lite#crop#y#out": "30",
        },
        "estimated_cost": {
            "nova-lite#preclassification#x#in": "0.001",
            "nova-lite#crop#y#in": "0.0008",
        },
    }

    _process_record(record, stats)

    assert stats["usage_stats"]["total_file_size_bytes"] == 1500000
    assert stats["usage_stats"]["total_pages"] == 3
    assert stats["usage_stats"]["total_bda_pages"] == 2
    # Reasons collapse into one per-model entry
    assert stats["usage_stats"]["total_bedrock_input_tokens"] == 1800  # 1000 + 800
    assert stats["usage_stats"]["total_bedrock_output_tokens"] == 80  # 50 + 30
    assert stats["usage_stats"]["total_estimated_cost"] == 0.0018
    assert stats["usage_stats"]["by_model"] == {
        "nova-lite": {"input_tokens": 1800, "output_tokens": 80, "estimated_cost": 0.0018}
    }


def test_process_record_pages_extracted_from_pages_by_service():
    """total_pages_extracted sums pages_by_service map values when present."""
    from decimal import Decimal

    stats = _initialize_stats("2026-02-20")
    record = {
        "file_name": "test.pdf",
        "pages_sent_to_bda": "2",
        "pages_by_service": {
            "bda#extraction#customOutput#pages": Decimal(2),
            "textract#extraction#analyzeId#pages": Decimal(1),
        },
    }

    _process_record(record, stats)

    assert stats["usage_stats"]["total_bda_pages"] == 2
    assert stats["usage_stats"]["total_pages_extracted"] == 3  # 2 BDA, 1 Textract


def test_process_record_pages_extracted_falls_back_to_pages_sent_to_bda():
    """total_pages_extracted falls back to pages_sent_to_bda for pre-deploy records."""
    stats = _initialize_stats("2026-02-20")
    record = {
        "file_name": "test.pdf",
        "pages_sent_to_bda": "3",
    }

    _process_record(record, stats)

    assert stats["usage_stats"]["total_bda_pages"] == 3
    assert stats["usage_stats"]["total_pages_extracted"] == 3


def test_process_record_total_cost_includes_service_page_costs():
    """total_estimated_cost sums the whole map; by_model stays LLM-only."""
    stats = _initialize_stats("2026-02-20")
    record = {
        "file_name": "test.pdf",
        "tokens_by_model": {"nova-lite#classification#x#in": "1000"},
        "estimated_cost": {
            "nova-lite#classification#x#in": "0.001",
            "bda#extraction#customOutput#pages": "0.04",
            "textract#extraction#analyzeId#pages": "0.025",
        },
    }

    _process_record(record, stats)

    assert stats["usage_stats"]["total_estimated_cost"] == 0.066
    assert stats["usage_stats"]["by_model"]["nova-lite"]["estimated_cost"] == 0.001


def test_process_record_service_cost_without_llm_calls_is_counted():
    """A record with only BDA/Textract cost (no LLM keys) still adds to the total."""
    stats = _initialize_stats("2026-02-20")
    record = {
        "file_name": "test.pdf",
        "estimated_cost": {"bda#extraction#standardOutput#pages": "0.01"},
    }

    _process_record(record, stats)

    assert stats["usage_stats"]["total_estimated_cost"] == 0.01
    assert stats["usage_stats"]["by_model"] == {}


def test_process_record_usage_stats_invalid_values_skipped():
    """Test _process_record skips invalid usage values via contextlib.suppress."""
    stats = _initialize_stats("2026-02-20")
    record = {
        "file_name": "bad.pdf",
        "process_status": "success",
        "created_at": "2026-02-20T10:00:00Z",
        "file_size_bytes": "not-a-number",
        "pages_detected": "NaN",
        "tokens_by_model": {"nova-lite#crop#y#in": "invalid", "nova-lite#legacy": {"a": 1}},
    }

    _process_record(record, stats)

    assert stats["usage_stats"]["total_file_size_bytes"] == 0
    assert stats["usage_stats"]["total_pages"] == 0
    assert stats["usage_stats"]["total_bedrock_input_tokens"] == 0
    assert stats["usage_stats"]["total_bedrock_output_tokens"] == 0


def test_process_record_usage_stats_multiple_records():
    """Test _process_record accumulates across multiple records."""
    stats = _initialize_stats("2026-02-20")

    records = [
        {
            "file_name": "a.pdf",
            "process_status": "success",
            "created_at": "2026-02-20T10:00:00Z",
            "file_size_bytes": "500000",
            "pages_detected": "2",
            "pages_sent_to_bda": "2",
            "tokens_by_model": {"m1#a#b#in": "1000", "m1#a#b#out": "50"},
        },
        {
            "file_name": "b.pdf",
            "process_status": "success",
            "created_at": "2026-02-20T11:00:00Z",
            "file_size_bytes": "300000",
            "pages_detected": "1",
            "pages_sent_to_bda": "1",
            "tokens_by_model": {"m1#a#b#in": "600", "m1#a#b#out": "25"},
        },
    ]

    for record in records:
        _process_record(record, stats)

    assert stats["usage_stats"]["total_file_size_bytes"] == 800000
    assert stats["usage_stats"]["total_pages"] == 3
    assert stats["usage_stats"]["total_bda_pages"] == 3
    assert stats["usage_stats"]["total_bedrock_input_tokens"] == 1600  # 1000 + 600
    assert stats["usage_stats"]["total_bedrock_output_tokens"] == 75  # 50 + 25


def test_parse_athena_map_handles_text_rendering():
    from documentai_api.jobs.metrics_aggregator.main import _parse_athena_map

    raw = "{m#a#b#in=1000, m#a#b#out=100, m#c#d#in=7.68E-5}"
    assert _parse_athena_map(raw) == {
        "m#a#b#in": "1000",
        "m#a#b#out": "100",
        "m#c#d#in": "7.68E-5",
    }
    assert _parse_athena_map("{}") == {}
    assert _parse_athena_map("") == {}


def test_process_record_tolerates_unparsed_map_strings():
    stats = _initialize_stats("2026-02-20")
    record = {"file_name": "x.pdf", "tokens_by_model": "{a=1}", "estimated_cost": ""}
    _process_record(record, stats)
    assert stats["usage_stats"]["by_model"] == {}


def _legacy_record(**extra):
    return {
        "file_name": "old.pdf",
        "process_status": "success",
        "created_at": "2026-06-20T10:00:00Z",
        "preclassification_model_id": "us.amazon.nova-lite-v1:0",
        "preclassification_input_tokens": "1000",
        "preclassification_output_tokens": "50",
        "crop_model_id": "us.amazon.nova-lite-v1:0",
        "crop_input_tokens": "800",
        "crop_output_tokens": "30",
        **extra,
    }


def test_process_record_falls_back_to_legacy_columns():
    """Records written before tokensByModel are counted from preclassification/crop columns."""
    stats = _initialize_stats("2026-06-20")
    _process_record(_legacy_record(), stats)

    usage = stats["usage_stats"]
    assert usage["total_bedrock_input_tokens"] == 1800
    assert usage["total_bedrock_output_tokens"] == 80
    assert usage["by_model"]["us.amazon.nova-lite-v1:0"]["input_tokens"] == 1800
    assert usage["total_estimated_cost"] > 0  # priced from token counts


def test_process_record_legacy_fallback_skips_empty_values():
    stats = _initialize_stats("2026-06-20")
    record = _legacy_record(
        preclassification_input_tokens="",
        preclassification_output_tokens="",
        crop_input_tokens="invalid",
        crop_output_tokens="",
    )
    _process_record(record, stats)
    assert stats["usage_stats"]["by_model"] == {}
    assert stats["usage_stats"]["total_bedrock_input_tokens"] == 0


def test_process_record_current_keys_win_over_legacy_columns():
    """A record with both sources is counted once, from the maps."""
    stats = _initialize_stats("2026-12-09")
    record = _legacy_record(
        tokens_by_model={"m1#a#b#in": "10", "m1#a#b#out": "2"},
        estimated_cost={"m1#a#b#in": "0.5"},
    )
    _process_record(record, stats)

    usage = stats["usage_stats"]
    assert usage["total_bedrock_input_tokens"] == 10
    assert list(usage["by_model"]) == ["m1"]
