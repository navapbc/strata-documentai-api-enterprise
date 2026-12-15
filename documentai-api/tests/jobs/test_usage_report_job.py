"""Tests for usage_report job."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from moto import mock_aws

from documentai_api.constants.metrics import METRICS_USAGE_REPORT_S3_PREFIX
from documentai_api.jobs.usage_report.handler import handler
from documentai_api.jobs.usage_report.main import (
    _build_daily_model_usage_query,
    _build_daily_usage_query,
    generate_daily_usage,
    generate_usage_report,
    main,
)


def test_build_daily_usage_query_structure():
    """Test SQL query contains expected structural elements.

    NOTE: SQL aggregation correctness (LEAST cap, NULL filtering, token summing,
    dedup) is not unit-testable without a real Athena engine. This test only
    verifies structural integrity. Correctness is currently verified via manual
    runs (make usage-report MONTH=... against a deployed environment).
    """
    query = _build_daily_usage_query("test_db", "test_table", "2026-06")

    # Table reference
    assert "test_db.test_table" in query
    # Month range with correct last day
    assert "2026-06-01" in query
    assert "2026-06-30" in query
    # Deduplication
    assert "ROW_NUMBER() OVER" in query
    assert "PARTITION BY file_name" in query
    # Grouped by date
    assert "GROUP BY" in query
    assert "date" in query
    # BDA pages tracked directly (not derived from pages_detected)
    assert "pages_sent_to_bda" in query
    # pages received come from pages_detected, not the per-service page map
    assert "pages_detected" in query
    assert "pages_by_service" not in query
    # Tokens now come from the per-model query, not the legacy columns
    assert "tokens_by_model" not in query
    assert "preclassification_input_tokens" not in query


def test_build_daily_model_usage_query_structure():
    """Per-model query unnests tokens_by_model and joins cost by the shared key."""
    query = _build_daily_model_usage_query("test_db", "test_table", "2026-06")

    assert "test_db.test_table" in query
    assert "PARTITION BY file_name" in query
    assert "UNNEST(tokens_by_model)" in query
    assert "element_at(estimated_cost, t.k)" in query
    assert "split_part(t.k, '#', 4) IN ('in', 'out')" in query
    # Pre-tokensByModel records fall back to the legacy columns
    assert "preclassification_input_tokens" in query
    assert "crop_input_tokens" in query
    assert "UNION ALL" in query


def test_build_daily_usage_query_february():
    """February uses correct last day (28 or 29), not 31."""
    query = _build_daily_usage_query("db", "tbl", "2026-02")
    assert "2026-02-28" in query
    assert "2026-02-31" not in query

    # Leap year
    query = _build_daily_usage_query("db", "tbl", "2024-02")
    assert "2024-02-29" in query


def test_build_daily_usage_query_current_month_excludes_today():
    """Current month query stops at yesterday to avoid double-counting with live augmentation."""
    from freezegun import freeze_time

    with freeze_time("2026-07-15 12:00:00", tz_offset=0):
        query = _build_daily_usage_query("db", "tbl", "2026-07")

    # Should end at yesterday (July 14), not today or month-end
    assert "2026-07-14" in query
    assert "2026-07-15" not in query
    assert "2026-07-31" not in query


def test_build_daily_usage_query_past_month_includes_full_range():
    """Past month query includes the full month regardless of today."""
    query = _build_daily_usage_query("db", "tbl", "2026-06")
    assert "2026-06-01" in query
    assert "2026-06-30" in query


@pytest.mark.parametrize("invalid_month", ["2026-1", "junk", "2026-06-01"])
def test_generate_daily_usage_invalid_month(invalid_month):
    """Test that an invalid month format raises ValueError."""
    with pytest.raises(ValueError, match="Invalid month format"):
        generate_daily_usage(invalid_month)


def test_generate_usage_report_happy_path():
    """Test generate_usage_report sums daily data into tenant totals."""
    daily_data = {
        "2026-06-15": [
            {
                "tenant_id": "tenant-a",
                "total_records": 30,
                "total_bda_invocations": 25,
                "total_file_size_bytes": 600000,
                "total_bda_pages": 25,
                "total_pages_received": 26,
                "total_bedrock_input_tokens": 3000,
                "total_bedrock_output_tokens": 120,
            },
            {
                "tenant_id": "tenant-b",
                "total_records": 10,
                "total_bda_invocations": 10,
                "total_file_size_bytes": 500000,
                "total_bda_pages": 10,
                "total_pages_received": 11,
                "total_bedrock_input_tokens": 1000,
                "total_bedrock_output_tokens": 50,
            },
        ],
        "2026-06-16": [
            {
                "tenant_id": "tenant-a",
                "total_records": 20,
                "total_bda_invocations": 20,
                "total_file_size_bytes": 400000,
                "total_bda_pages": 20,
                "total_pages_received": 21,
                "total_bedrock_input_tokens": 2000,
                "total_bedrock_output_tokens": 80,
            },
        ],
    }

    result = generate_usage_report("2026-06", daily_data)

    assert result["month"] == "2026-06"
    assert result["report_type"] == "usage_only"
    assert len(result["tenants"]) == 2

    # Sorted by total_records desc
    tenant_a = result["tenants"][0]
    assert tenant_a["tenant_id"] == "tenant-a"
    assert tenant_a["total_records"] == 50  # 30 + 20
    assert tenant_a["total_bda_invocations"] == 45
    assert tenant_a["total_file_size_bytes"] == 1000000
    assert tenant_a["total_bda_pages"] == 45
    assert tenant_a["total_pages_received"] == 47  # 26 + 21
    assert tenant_a["total_bedrock_input_tokens"] == 5000
    assert tenant_a["total_bedrock_output_tokens"] == 200

    tenant_b = result["tenants"][1]
    assert tenant_b["tenant_id"] == "tenant-b"
    assert tenant_b["total_records"] == 10


def test_generate_usage_report_empty_result():
    """Test generate_usage_report returns message when no data found."""
    result = generate_usage_report("2026-06", {})

    assert result["month"] == "2026-06"
    assert result["tenants"] == []
    assert result["message"] == "No data found"


def test_generate_usage_report_missing_env(monkeypatch):
    """Test generate_usage_report raises when env vars are missing."""
    monkeypatch.delenv("GLUE_DATABASE_NAME", raising=False)
    monkeypatch.delenv("DDB_RAW_DATA_TABLE_NAME", raising=False)
    monkeypatch.delenv("ATHENA_WORKGROUP_NAME", raising=False)
    monkeypatch.setenv("DDB_EXPORT_BUCKET_NAME", "test-bucket")

    with pytest.raises(ValueError, match="GLUE_DATABASE_NAME"):
        generate_daily_usage("2026-06")


@mock_aws
def test_main_writes_to_s3(s3_client, s3_bucket, monkeypatch):
    """Test main writes monthly and daily reports to the correct S3 keys."""
    monkeypatch.setenv("GLUE_DATABASE_NAME", "test_db")
    monkeypatch.setenv("DDB_RAW_DATA_TABLE_NAME", "test_table")
    monkeypatch.setenv("ATHENA_WORKGROUP_NAME", "test_workgroup")
    monkeypatch.setenv("DDB_EXPORT_BUCKET_NAME", "test-bucket")

    daily_rows = [
        {
            "date": "2026-06-15",
            "tenant_id": "tenant-a",
            "total_records": "3",
            "total_bda_invocations": "3",
            "total_file_size_bytes": "60000",
            "total_bda_pages": "3",
            "total_pages_received": "3",
        },
        {
            "date": "2026-06-16",
            "tenant_id": "tenant-a",
            "total_records": "2",
            "total_bda_invocations": "2",
            "total_file_size_bytes": "40000",
            "total_bda_pages": "2",
            "total_pages_received": "2",
        },
    ]

    with patch(
        "documentai_api.jobs.usage_report.main._execute_query",
        side_effect=[
            daily_rows,
            [
                {
                    "date": "2026-06-15",
                    "tenant_id": "tenant-a",
                    "model_id": "nova-pro",
                    "input_tokens": "300.0",
                    "output_tokens": "12.0",
                    "estimated_cost": "0.002",
                }
            ],
        ],
    ):
        result = main("2026-06")

    assert result["statusCode"] == 200
    assert result["month"] == "2026-06"
    assert result["tenant_count"] == 1
    assert result["daily_days"] == 2
    assert f"{METRICS_USAGE_REPORT_S3_PREFIX}=2026-06/report.json" in result["output_location"]

    # Verify monthly S3 content (derived from daily sums)
    obj = s3_client.get_object(
        Bucket="test-bucket", Key=f"{METRICS_USAGE_REPORT_S3_PREFIX}=2026-06/report.json"
    )
    report = json.loads(obj["Body"].read().decode())
    assert report["month"] == "2026-06"
    assert len(report["tenants"]) == 1
    assert report["tenants"][0]["tenant_id"] == "tenant-a"
    assert report["tenants"][0]["total_records"] == 5  # 3 + 2

    # Verify daily S3 content
    from documentai_api.constants.metrics import METRICS_USAGE_REPORT_DAILY_S3_PREFIX

    obj = s3_client.get_object(
        Bucket="test-bucket",
        Key=f"{METRICS_USAGE_REPORT_DAILY_S3_PREFIX}=2026-06-15/tenant=tenant-a/stats.json",
    )
    daily_stat = json.loads(obj["Body"].read().decode())
    assert daily_stat["total_records"] == 3

    # Global daily file sums across tenants
    obj = s3_client.get_object(
        Bucket="test-bucket",
        Key=f"{METRICS_USAGE_REPORT_DAILY_S3_PREFIX}=2026-06-15/stats.json",
    )
    global_stat = json.loads(obj["Body"].read().decode())
    assert global_stat["total_records"] == 3


def test_handler_current_month(monkeypatch):
    """Test handler resolves 'current' to the current UTC month."""
    monkeypatch.setenv("GLUE_DATABASE_NAME", "test_db")
    monkeypatch.setenv("DDB_RAW_DATA_TABLE_NAME", "test_table")
    monkeypatch.setenv("ATHENA_WORKGROUP_NAME", "test_workgroup")
    monkeypatch.setenv("DDB_EXPORT_BUCKET_NAME", "test-bucket")

    expected_month = datetime.now(UTC).strftime("%Y-%m")

    with patch("documentai_api.jobs.usage_report.handler.main") as mock_main:
        mock_main.return_value = {"statusCode": 200, "month": expected_month}
        handler({"month": "current"}, None)
        mock_main.assert_called_once_with(expected_month)


def test_handler_previous_month(monkeypatch):
    """Test handler resolves 'previous' to the previous UTC month."""
    monkeypatch.setenv("GLUE_DATABASE_NAME", "test_db")
    monkeypatch.setenv("DDB_RAW_DATA_TABLE_NAME", "test_table")
    monkeypatch.setenv("ATHENA_WORKGROUP_NAME", "test_workgroup")
    monkeypatch.setenv("DDB_EXPORT_BUCKET_NAME", "test-bucket")

    first_of_month = datetime.now(UTC).replace(day=1)
    expected_month = (first_of_month - timedelta(days=1)).strftime("%Y-%m")

    with patch("documentai_api.jobs.usage_report.handler.main") as mock_main:
        mock_main.return_value = {"statusCode": 200, "month": expected_month}
        handler({"month": "previous"}, None)
        mock_main.assert_called_once_with(expected_month)


def test_handler_explicit_month(monkeypatch):
    """Test handler passes explicit YYYY-MM through unchanged."""
    monkeypatch.setenv("GLUE_DATABASE_NAME", "test_db")
    monkeypatch.setenv("DDB_RAW_DATA_TABLE_NAME", "test_table")
    monkeypatch.setenv("ATHENA_WORKGROUP_NAME", "test_workgroup")
    monkeypatch.setenv("DDB_EXPORT_BUCKET_NAME", "test-bucket")

    with patch("documentai_api.jobs.usage_report.handler.main") as mock_main:
        mock_main.return_value = {"statusCode": 200, "month": "2026-03"}
        handler({"month": "2026-03"}, None)
        mock_main.assert_called_once_with("2026-03")


def test_handler_missing_month():
    """Test handler raises when month is not provided."""
    with pytest.raises(ValueError, match="month"):
        handler({}, None)


def test_generate_daily_usage_prices_and_merges_legacy_model_rows(monkeypatch):
    """Legacy rows (no recorded cost) are priced from tokens and merged with current rows."""
    monkeypatch.setenv("GLUE_DATABASE_NAME", "db")
    monkeypatch.setenv("DDB_RAW_DATA_TABLE_NAME", "tbl")
    monkeypatch.setenv("ATHENA_WORKGROUP_NAME", "wg")
    # scalar total sums whole cost maps: 0.5 LLM + 0.1 BDA/Textract page cost
    scalar = [
        {
            "date": "2026-06-15",
            "tenant_id": "t",
            "total_records": "2",
            "total_estimated_cost": "0.6",
        }
    ]
    base = {"date": "2026-06-15", "tenant_id": "t", "model_id": "m1"}
    model_rows = [
        {**base, "input_tokens": "1000.0", "output_tokens": "100.0", "estimated_cost": "0.5"},
        {**base, "input_tokens": "300.0", "output_tokens": "30.0", "estimated_cost": ""},
    ]
    with (
        patch(
            "documentai_api.jobs.usage_report.main._execute_query",
            side_effect=[scalar, model_rows],
        ),
        patch("documentai_api.jobs.usage_report.main.compute_llm_cost", return_value=0.25),
    ):
        result = generate_daily_usage("2026-06")

    row = result["2026-06-15"][0]
    assert row["by_model"]["m1"] == {
        "input_tokens": 1300,
        "output_tokens": 130,
        "estimated_cost": 0.75,
    }
    assert row["total_bedrock_input_tokens"] == 1300
    # 0.6 from the cost maps (incl. service cost) + 0.25 priced legacy; by_model is LLM-only
    assert row["total_estimated_cost"] == pytest.approx(0.85)


@mock_aws
def test_main_skips_digest_when_disabled(s3_client, s3_bucket, monkeypatch):
    """--no-digest (digest=False) must never call the digest sender."""
    monkeypatch.setenv("GLUE_DATABASE_NAME", "test_db")
    monkeypatch.setenv("DDB_RAW_DATA_TABLE_NAME", "test_table")
    monkeypatch.setenv("ATHENA_WORKGROUP_NAME", "test_workgroup")
    monkeypatch.setenv("DDB_EXPORT_BUCKET_NAME", "test-bucket")

    with (
        patch("documentai_api.jobs.usage_report.main._execute_query", side_effect=[[], []]),
        patch("documentai_api.jobs.usage_report.main.send_digest") as mock_digest,
    ):
        result = main("2026-06", digest=False)

    mock_digest.assert_not_called()
    assert result["digest_status"] == "skipped_disabled"


@mock_aws
def test_main_attempts_digest_without_force_by_default(s3_client, s3_bucket, monkeypatch):
    """The Lambda path attempts the digest and respects the sent-marker."""
    monkeypatch.setenv("GLUE_DATABASE_NAME", "test_db")
    monkeypatch.setenv("DDB_RAW_DATA_TABLE_NAME", "test_table")
    monkeypatch.setenv("ATHENA_WORKGROUP_NAME", "test_workgroup")
    monkeypatch.setenv("DDB_EXPORT_BUCKET_NAME", "test-bucket")

    with (
        patch("documentai_api.jobs.usage_report.main._execute_query", side_effect=[[], []]),
        patch(
            "documentai_api.jobs.usage_report.main.send_digest", return_value="sent"
        ) as mock_digest,
    ):
        result = main("2026-06")

    mock_digest.assert_called_once()
    assert mock_digest.call_args.kwargs["force"] is False
    assert result["digest_status"] == "sent"


def test_resolve_month_current_and_previous():
    from freezegun import freeze_time

    from documentai_api.jobs.usage_report.main import resolve_month

    with freeze_time("2026-03-15 08:00:00"):
        assert resolve_month("current") == "2026-03"
        assert resolve_month("previous") == "2026-02"
    with freeze_time("2026-01-02 08:00:00"):
        assert resolve_month("previous") == "2025-12"


def test_resolve_month_passes_explicit_month_through():
    from documentai_api.jobs.usage_report.main import resolve_month

    assert resolve_month("2026-06") == "2026-06"
