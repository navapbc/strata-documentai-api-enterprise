"""Tests for the usage_digest job."""

import json
import re
from datetime import datetime
from typing import Any
from unittest.mock import patch

import pytest
from botocore.exceptions import ClientError
from freezegun import freeze_time
from typer.testing import CliRunner

from documentai_api.constants.email import DigestFrequency, DigestStatus
from documentai_api.constants.metrics import (
    METRICS_USAGE_REPORT_DAILY_S3_PREFIX,
    METRICS_USAGE_REPORT_S3_PREFIX,
)
from documentai_api.jobs.usage_digest.cli import app
from documentai_api.jobs.usage_digest.handler import handler
from documentai_api.jobs.usage_digest.main import _group_due, _is_frequency_due, is_recipient, main
from documentai_api.models.settings import UsageDigestSchedule
from documentai_api.utils.usage_digest import _format_cost

BUCKET = "test-bucket"
YESTERDAY = "2026-12-15"
# 13:05 UTC = 8:05 AM Eastern (EST), just past the default 8 AM send time
DIGEST_SEND_TIME = "2026-12-16 13:05:00"
MARKER = f"{METRICS_USAGE_REPORT_DAILY_S3_PREFIX}={YESTERDAY}/digest-sent"

_MAIN = "documentai_api.jobs.usage_digest.main"


def _make_usage_stats(records: int, pages: int, cost: float, **extra: Any) -> dict[str, Any]:
    return {
        "total_records": records,
        "total_pages_received": pages,
        "total_estimated_cost": cost,
        **extra,
    }


def _put_daily_file(s3: Any, date_str: str, name: str, body: dict[str, Any]) -> None:
    s3.put_object(
        Bucket=BUCKET,
        Key=f"{METRICS_USAGE_REPORT_DAILY_S3_PREFIX}={date_str}/{name}",
        Body=json.dumps(body),
    )


def _write_daily_report(s3: Any, tenants: list[dict[str, Any]] | None = None) -> None:
    """Yesterday's global + per-tenant files and two earlier days of the month."""
    tenants = tenants or [
        _make_usage_stats(56, 56, 2.17, tenant_id="gsa-idp-demo"),
        _make_usage_stats(5, 7, 0.23, tenant_id="smoke-tenant"),
    ]
    day_total = {
        "total_records": sum(t["total_records"] for t in tenants),
        "total_pages_received": sum(t["total_pages_received"] for t in tenants),
        "total_estimated_cost": round(sum(t["total_estimated_cost"] for t in tenants), 6),
    }
    _put_daily_file(s3, YESTERDAY, "stats.json", {"date": YESTERDAY, **day_total})
    for t in tenants:
        _put_daily_file(s3, YESTERDAY, f"tenant={t['tenant_id']}/stats.json", t)
    _put_daily_file(s3, "2026-12-01", "stats.json", _make_usage_stats(100, 120, 1.0))
    _put_daily_file(s3, "2026-12-14", "stats.json", _make_usage_stats(700, 800, 10.0))


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("SES_ENABLED", "true")
    monkeypatch.setenv("SES_SENDER", "noreply@example.com")
    monkeypatch.setenv("APP_BASE_URL", "https://app.example.com")
    monkeypatch.setenv("DDB_EXPORT_BUCKET_NAME", BUCKET)
    monkeypatch.setenv(
        "EMAIL_NOTIFICATION_RECIPIENTS_TABLE_NAME", "test-email-notification-recipients"
    )


@pytest.fixture
def s3(s3_client):
    s3_client.create_bucket(Bucket=BUCKET)
    return s3_client


@pytest.fixture(autouse=True)
def schedule(mocker):
    return mocker.patch(
        f"{_MAIN}.get_digest_schedule",
        return_value=UsageDigestSchedule(hour=8, timezone="America/New_York"),
    )


def _sub(email: str, frequency: str = "daily", day: int | None = None) -> dict[str, Any]:
    """A stored recipient with the usage digest turned on."""
    item: dict[str, Any] = {"email": email, "digestFrequency": frequency}
    if day is not None:
        item["digestDay"] = day
    return item


@pytest.fixture(autouse=True)
def recipients(mocker):  # the usage-digest subscribers, as stored
    return mocker.patch(f"{_MAIN}._get_subscribers", return_value=[_sub("ops@example.com")])


@pytest.fixture
def send(mocker):
    return mocker.patch("documentai_api.utils.usage_digest.ses_service.send_email")


def _has_table_row(html: str, *cells: str) -> bool:
    """True if the given cell texts appear consecutively in the rendered HTML."""
    texts = [t.strip() for t in re.findall(r">([^<>]+)<", html) if t.strip()]
    n = len(cells)
    return any(tuple(texts[i : i + n]) == cells for i in range(len(texts) - n + 1))


def _digest_marker_exists(s3: Any) -> bool:
    return "Contents" in s3.list_objects_v2(Bucket=BUCKET, Prefix=MARKER)


def _run_digest(force: bool = False, date: str | None = None) -> str:
    return main(force=force, date=date)["digest_status"]


def _write_monthly_report(s3: Any, month: str = "2026-12") -> None:
    """The monthly report.json, as the usage-report job rewrites it each run."""
    s3.put_object(
        Bucket=BUCKET, Key=f"{METRICS_USAGE_REPORT_S3_PREFIX}={month}/report.json", Body=b"{}"
    )


##############################################################################
# Scheduling
##############################################################################


@freeze_time("2026-12-16 12:05:00")  # 7:05 AM Eastern
def test_not_due_before_send_hour(s3, send):
    _write_daily_report(s3)
    assert _run_digest() == DigestStatus.SKIPPED_NOT_DUE
    send.assert_not_called()


@freeze_time("2026-12-16 12:05:00")
def test_due_hour_follows_configured_timezone(s3, send, schedule):
    schedule.return_value = UsageDigestSchedule(hour=7, timezone="America/New_York")
    _write_daily_report(s3)
    assert _run_digest() == DigestStatus.SENT


@freeze_time("2026-07-16 12:05:00")  # 8:05 AM Eastern in summer (EDT)
def test_due_hour_handles_daylight_saving(s3, send):
    _put_daily_file(s3, "2026-07-15", "stats.json", _make_usage_stats(1, 1, 0.01))
    _put_daily_file(
        s3, "2026-07-15", "tenant=t1/stats.json", _make_usage_stats(1, 1, 0.01, tenant_id="t1")
    )
    assert _run_digest() == DigestStatus.SENT


@freeze_time("2026-12-16 18:05:00")  # later the same day: still due if not yet sent
def test_sends_on_later_run_if_not_yet_sent(s3, send):
    _write_daily_report(s3)
    assert _run_digest() == DigestStatus.SENT


@freeze_time(DIGEST_SEND_TIME)
def test_report_pending_when_yesterday_not_written(s3, send):
    assert _run_digest() == DigestStatus.SKIPPED_REPORT_PENDING
    send.assert_not_called()
    assert not _digest_marker_exists(s3)


@freeze_time(DIGEST_SEND_TIME)
def test_force_ignores_send_hour(s3, send, schedule):
    schedule.return_value = UsageDigestSchedule(hour=23, timezone="America/New_York")
    _write_daily_report(s3)
    assert _run_digest(force=True) == DigestStatus.SENT


##############################################################################
# Once per date
##############################################################################


@freeze_time(DIGEST_SEND_TIME)
def test_sent_writes_marker(s3, send):
    _write_daily_report(s3)
    assert _run_digest() == DigestStatus.SENT
    send.assert_called_once()
    assert _digest_marker_exists(s3)


@freeze_time(DIGEST_SEND_TIME)
def test_already_sent_skips_without_reading_report(s3, send):
    s3.put_object(Bucket=BUCKET, Key=MARKER, Body=b"")
    assert _run_digest() == DigestStatus.SKIPPED_ALREADY_SENT
    send.assert_not_called()


@freeze_time(DIGEST_SEND_TIME)
def test_conditional_marker_write_loses_race(s3, send, mocker):
    _write_daily_report(s3)
    mocker.patch(f"{_MAIN}._write_marker", return_value=False)
    assert _run_digest() == DigestStatus.SKIPPED_ALREADY_SENT
    send.assert_not_called()


@freeze_time(DIGEST_SEND_TIME)
def test_force_resends_and_keeps_marker(s3, send):
    _write_daily_report(s3)
    s3.put_object(Bucket=BUCKET, Key=MARKER, Body=b"")
    assert _run_digest(force=True) == DigestStatus.SENT
    send.assert_called_once()
    assert _digest_marker_exists(s3)


@freeze_time(DIGEST_SEND_TIME)
def test_force_records_marker_after_send(s3, send):
    _write_daily_report(s3)
    assert _run_digest(force=True) == DigestStatus.SENT
    assert _digest_marker_exists(s3)


##############################################################################
# Skips
##############################################################################


@freeze_time(DIGEST_SEND_TIME)
def test_skipped_when_ses_disabled(s3, monkeypatch, send):
    monkeypatch.setenv("SES_ENABLED", "false")
    _write_daily_report(s3)
    assert _run_digest() == DigestStatus.SKIPPED_NOT_CONFIGURED


##############################################################################
# Recipient frequency
##############################################################################

_MONDAY = datetime(2026, 1, 5)
_WEDNESDAY = datetime(2026, 1, 7)
_FIRST_OF_MONTH = datetime(2026, 2, 1)


@pytest.mark.parametrize(
    ("frequency", "digest_day", "local_date", "expected"),
    [
        ("daily", None, _WEDNESDAY, True),
        ("weekly", 2, _WEDNESDAY, True),
        ("weekly", 0, _WEDNESDAY, False),
        ("weekly", None, _MONDAY, True),  # no stored day falls back to Monday
        ("weekly", None, _WEDNESDAY, False),
        ("monthly", None, _FIRST_OF_MONTH, True),
        ("monthly", None, _WEDNESDAY, False),
    ],
)
def test_is_frequency_due(frequency, digest_day, local_date, expected):
    assert _is_frequency_due(frequency, digest_day, local_date) is expected


def test_group_due_only_includes_those_due():
    subscribers = [
        {"email": "legacy@example.com"},  # no frequency stored counts as daily
        _sub("daily@example.com"),
        _sub("wed@example.com", "weekly", 2),
        _sub("mon@example.com", "weekly", 0),
        _sub("monthly@example.com", "monthly"),
        _sub("odd@example.com", "yearly"),  # unreadable value falls back to daily
    ]

    assert _group_due(subscribers, _WEDNESDAY) == {
        DigestFrequency.DAILY: ["legacy@example.com", "daily@example.com", "odd@example.com"],
        DigestFrequency.WEEKLY: ["wed@example.com"],
    }


@freeze_time(DIGEST_SEND_TIME)
def test_none_due_when_subscribers_exist_but_none_are_due(s3, send, recipients):
    recipients.return_value = [_sub("mon@example.com", "weekly", 0)]  # not a Monday
    _write_daily_report(s3)

    assert _run_digest() == DigestStatus.SKIPPED_NONE_DUE
    send.assert_not_called()
    assert not _digest_marker_exists(s3)


##############################################################################
# Weekly and monthly digests
##############################################################################


def _write_day(
    s3: Any,
    date_str: str,
    records: int = 10,
    pages: int = 10,
    cost: float = 1.0,
    tenants: dict[str, int] | None = None,
) -> None:
    _put_daily_file(s3, date_str, "stats.json", _make_usage_stats(records, pages, cost))
    for tenant_id, tenant_records in (tenants or {}).items():
        _put_daily_file(
            s3,
            date_str,
            f"tenant={tenant_id}/stats.json",
            _make_usage_stats(tenant_records, tenant_records, 0.5, tenant_id=tenant_id),
        )


def _marker_at(s3: Any, date_str: str, name: str) -> bool:
    """True if exactly this marker object exists (not just another key sharing its prefix)."""
    key = f"{METRICS_USAGE_REPORT_DAILY_S3_PREFIX}={date_str}/{name}"
    listed = s3.list_objects_v2(Bucket=BUCKET, Prefix=key).get("Contents", [])
    return any(obj["Key"] == key for obj in listed)


@freeze_time(DIGEST_SEND_TIME)
def test_weekly_sums_seven_days_and_merges_tenants(s3, send, recipients):
    recipients.return_value = [_sub("weekly@example.com", "weekly", 2)]
    for n in range(9, 16):
        _write_day(s3, f"2026-12-{n:02d}")
    _write_day(s3, "2026-12-09", tenants={"acme": 3})
    _write_day(s3, "2026-12-15", tenants={"acme": 4, "zeta": 1})
    # Outside the window, so it must not be counted
    _write_day(s3, "2026-12-08", records=1000)

    assert _run_digest() == DigestStatus.SENT

    kwargs = send.call_args.kwargs
    assert kwargs["subject"] == "DocumentAI weekly digest - Dec 9-15, 2026"
    html = kwargs["html_body"]
    assert "Weekly usage for Dec 9-15, 2026 (UTC)" in html
    assert _has_table_row(html, "Week (Dec 9-15)", "70", "70", "$7.00")
    assert _has_table_row(html, "Tenant usage (Dec 9-15)", "Docs", "Pages", "Est. cost")
    assert _has_table_row(html, "acme", "7", "7", "$1.00")
    assert _has_table_row(html, "zeta", "1", "1", "$0.50")
    assert _marker_at(s3, YESTERDAY, "digest-sent-weekly")
    assert not _marker_at(s3, YESTERDAY, "digest-sent")


@freeze_time(DIGEST_SEND_TIME)
def test_weekly_waits_for_the_last_day_only(s3, send, recipients):
    recipients.return_value = [_sub("weekly@example.com", "weekly", 2)]
    _write_day(s3, "2026-12-14")  # the final day (Dec 15) has no files and no monthly report

    assert _run_digest() == DigestStatus.SKIPPED_REPORT_PENDING
    send.assert_not_called()


@freeze_time(DIGEST_SEND_TIME)
def test_weekly_counts_earlier_missing_days_as_zero(s3, send, recipients):
    recipients.return_value = [_sub("weekly@example.com", "weekly", 2)]
    _write_day(s3, YESTERDAY, records=5, pages=6, cost=0.5)

    assert _run_digest() == DigestStatus.SENT
    assert _has_table_row(send.call_args.kwargs["html_body"], "Week (Dec 9-15)", "5", "6", "$0.50")


@freeze_time("2026-12-03 13:05:00")
def test_weekly_window_can_cross_a_month_boundary(s3, send, recipients):
    recipients.return_value = [_sub("weekly@example.com", "weekly", 3)]
    _write_day(s3, "2026-11-30", records=20, pages=20, cost=2.0)
    _write_day(s3, "2026-12-02", records=10, pages=10, cost=1.0)

    assert _run_digest() == DigestStatus.SENT

    kwargs = send.call_args.kwargs
    assert kwargs["subject"] == "DocumentAI weekly digest - Nov 26-Dec 2, 2026"
    assert _has_table_row(kwargs["html_body"], "Week (Nov 26-Dec 2)", "30", "30", "$3.00")
    # Month to date only counts December
    assert _has_table_row(kwargs["html_body"], "Month to date (Dec 1-2)", "10", "10", "$1.00")


@freeze_time("2026-12-01 13:05:00")
def test_monthly_covers_the_whole_previous_month(s3, send, recipients):
    recipients.return_value = [_sub("monthly@example.com", "monthly")]
    _write_day(s3, "2026-11-01", records=100, pages=100, cost=10.0)
    _write_day(s3, "2026-11-15", records=50, pages=60, cost=5.0)
    _write_day(s3, "2026-11-30", records=25, pages=30, cost=2.5, tenants={"acme": 25})

    assert _run_digest() == DigestStatus.SENT

    kwargs = send.call_args.kwargs
    assert kwargs["subject"] == "DocumentAI monthly digest - November 2026"
    html = kwargs["html_body"]
    assert "Monthly usage for November 2026 (UTC)" in html
    assert _has_table_row(html, "November 2026", "175", "190", "$17.50")
    assert "Month to date" not in html
    assert _marker_at(s3, "2026-11-30", "digest-sent-monthly")


@freeze_time(DIGEST_SEND_TIME)
def test_each_frequency_sends_its_own_email_and_marker(s3, send, recipients):
    recipients.return_value = [
        _sub("daily@example.com"),
        _sub("weekly@example.com", "weekly", 2),
    ]
    _write_daily_report(s3)

    assert _run_digest() == DigestStatus.SENT

    subjects = {c.kwargs["recipient"]: c.kwargs["subject"] for c in send.call_args_list}
    assert subjects["daily@example.com"] == "DocumentAI daily digest - Dec 15, 2026"
    assert subjects["weekly@example.com"] == "DocumentAI weekly digest - Dec 9-15, 2026"
    assert _marker_at(s3, YESTERDAY, "digest-sent-weekly")

    # A later run sends neither again
    send.reset_mock()
    assert _run_digest() == DigestStatus.SKIPPED_ALREADY_SENT
    send.assert_not_called()


@freeze_time(DIGEST_SEND_TIME)
def test_weekly_marker_does_not_block_daily(s3, send, recipients):
    _write_daily_report(s3)
    _put_daily_file(s3, YESTERDAY, "digest-sent-weekly", {})

    assert _run_digest() == DigestStatus.SENT
    assert send.call_count == 1
    assert send.call_args.kwargs["subject"].startswith("DocumentAI daily digest")


@freeze_time(DIGEST_SEND_TIME)
def test_skipped_when_no_recipients(s3, recipients, send):
    recipients.return_value = []
    _write_daily_report(s3)
    assert _run_digest() == DigestStatus.SKIPPED_NOT_CONFIGURED
    assert not _digest_marker_exists(s3)


@freeze_time(DIGEST_SEND_TIME)
def test_zero_activity_day_still_sends(s3, send):
    # usage-report writes no daily file for a day with no activity; report.json rewritten
    # after the day ended shows the day is covered
    _put_daily_file(s3, "2026-12-14", "stats.json", _make_usage_stats(700, 800, 10.0))
    with freeze_time("2026-12-16 06:00:00"):
        _write_monthly_report(s3)
    assert _run_digest() == DigestStatus.SENT
    assert _digest_marker_exists(s3)

    html = send.call_args.kwargs["html_body"]
    assert _has_table_row(html, "Dec 15", "0", "0", "$0.00")
    assert _has_table_row(html, "Month to date (Dec 1-15)", "700", "800", "$10.00")
    assert "No documents were processed on December 15." in html
    assert "Tenant usage" not in html
    text = send.call_args.kwargs["text_body"]
    assert "Dec 15: 0 docs, 0 pages, $0.00" in text
    assert "No documents were processed on December 15." in text


@freeze_time(DIGEST_SEND_TIME)
def test_zero_record_stats_file_still_sends(s3, send):
    _put_daily_file(s3, YESTERDAY, "stats.json", _make_usage_stats(0, 0, 0))
    assert _run_digest() == DigestStatus.SENT
    assert "No documents were processed on December 15." in send.call_args.kwargs["html_body"]


@freeze_time(DIGEST_SEND_TIME)
def test_report_pending_when_monthly_report_predates_day_end(s3, send):
    # report.json from before the day ended doesn't cover it: wait for the next report run
    with freeze_time("2026-12-15 06:00:00"):
        _write_monthly_report(s3)
    assert _run_digest() == DigestStatus.SKIPPED_REPORT_PENDING
    send.assert_not_called()
    assert not _digest_marker_exists(s3)


@freeze_time(DIGEST_SEND_TIME)
def test_report_pending_when_no_files_at_all(s3, send):
    assert _run_digest() == DigestStatus.SKIPPED_REPORT_PENDING
    send.assert_not_called()


##############################################################################
# Manual date
##############################################################################


@freeze_time("2026-12-17 02:00:00")  # before the send hour, and Dec 16's report isn't written
def test_date_sends_that_day_now_and_records_marker(s3, send):
    _write_daily_report(s3)
    s3.put_object(Bucket=BUCKET, Key=MARKER, Body=b"")  # already sent by the schedule
    assert _run_digest(date=YESTERDAY) == DigestStatus.SENT
    kwargs = send.call_args.kwargs
    assert kwargs["subject"] == "DocumentAI daily digest - Dec 15, 2026"
    assert _digest_marker_exists(s3)


@freeze_time("2026-12-17 02:00:00")
def test_date_result_reports_requested_date(s3, send):
    _write_daily_report(s3)

    assert main(date=YESTERDAY) == {
        "statusCode": 200,
        "date": YESTERDAY,
        "digest_status": DigestStatus.SENT,
    }


@freeze_time("2026-12-17 02:00:00")
@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("2026-12-5", "YYYY-MM-DD"),
        ("20261215", "YYYY-MM-DD"),
        ("2026-02-30", "not a valid calendar date"),
        ("2026-12-17", "completed UTC day"),
        ("2026-12-18", "completed UTC day"),
    ],
)
def test_date_rejects_bad_values(s3, send, value, message):
    with pytest.raises(ValueError, match=message):
        _run_digest(date=value)
    send.assert_not_called()


def test_main_requires_bucket(monkeypatch):
    monkeypatch.delenv("DDB_EXPORT_BUCKET_NAME", raising=False)

    with pytest.raises(ValueError, match="DDB_EXPORT_BUCKET_NAME"):
        main()


##############################################################################
# Send failures
##############################################################################


@freeze_time(DIGEST_SEND_TIME)
def test_sends_to_each_recipient(s3, send, recipients):
    recipients.return_value = [_sub("a@example.com"), _sub("b@example.com")]
    _write_daily_report(s3)
    assert _run_digest() == DigestStatus.SENT
    assert send.call_count == 2


@freeze_time(DIGEST_SEND_TIME)
def test_partial_failure_keeps_marker(s3, send, recipients):
    recipients.return_value = [_sub("bad@example.com"), _sub("good@example.com")]
    send.side_effect = [RuntimeError("SES rejected"), None]
    _write_daily_report(s3)
    assert _run_digest() == DigestStatus.FAILED
    assert send.call_count == 2
    assert _digest_marker_exists(s3)


@freeze_time(DIGEST_SEND_TIME)
def test_total_failure_deletes_marker_so_next_run_retries(s3, send):
    send.side_effect = RuntimeError("SES down")
    _write_daily_report(s3)
    assert _run_digest() == DigestStatus.FAILED
    assert not _digest_marker_exists(s3)


@freeze_time(DIGEST_SEND_TIME)
def test_force_total_failure_leaves_existing_marker(s3, send):
    send.side_effect = RuntimeError("SES down")
    _write_daily_report(s3)
    s3.put_object(Bucket=BUCKET, Key=MARKER, Body=b"")
    assert _run_digest(force=True) == DigestStatus.FAILED
    assert _digest_marker_exists(s3)


@freeze_time(DIGEST_SEND_TIME)
def test_render_failure_deletes_marker_and_raises(s3, send, mocker):
    _write_daily_report(s3)
    mocker.patch(
        "documentai_api.jobs.usage_digest.main.send_usage_digest_email",
        side_effect=RuntimeError("bad template"),
    )
    with pytest.raises(RuntimeError):
        _run_digest()
    assert not _digest_marker_exists(s3)


@freeze_time(DIGEST_SEND_TIME)
def test_unexpected_s3_error_propagates(s3, send):
    error = ClientError({"Error": {"Code": "AccessDenied", "Message": ""}}, "HeadObject")
    with (
        patch(f"{_MAIN}._marker_exists", side_effect=error),
        pytest.raises(ClientError),
    ):
        _run_digest()


##############################################################################
# Content
##############################################################################


# Testing the private _format_cost directly: the sub-cent rule ($0.0042, not $0.00) and
# rounding are easier to check here than by finding each amount in the rendered email.
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, "$0.00"),
        (3.654993565, "$3.65"),
        (1234.5, "$1,234.50"),
        (0.2293, "$0.23"),
        (0.004, "$0.0040"),
    ],
)
def test_format_cost(value, expected):
    assert _format_cost(value) == expected


@freeze_time(DIGEST_SEND_TIME)
def test_email_content(s3, send):
    _write_daily_report(s3)
    assert _run_digest() == DigestStatus.SENT

    kwargs = send.call_args.kwargs
    assert kwargs["subject"] == "DocumentAI daily digest - Dec 15, 2026"
    html = kwargs["html_body"]
    assert "Daily usage for Tuesday, December 15, 2026 (UTC)" in html
    assert _has_table_row(html, "Summary", "Docs", "Pages", "Est. cost")
    assert _has_table_row(html, "Dec 15", "61", "63", "$2.40")
    # Dec 1-15: Dec 1 + Dec 14 + Dec 15
    assert _has_table_row(html, "Month to date (Dec 1-15)", "861", "983", "$13.40")
    assert _has_table_row(html, "Tenant usage (December 15)", "Docs", "Pages", "Est. cost")
    assert "were processed" not in html
    assert html.index("gsa-idp-demo") < html.index("smoke-tenant")
    assert ">Pages<" in html
    assert ">Est. cost<" in html
    assert "https://app.example.com/#usage" in html
    assert "https://app.example.com/email-logo.png" in html
    # No separate cost note: "Est. cost" and "(UTC)" carry it; the footer is the list notice
    body, footer = html.split("border-top: 1px solid #e5e7eb", 1)
    assert "Costs are estimates" not in html
    assert "your address is on the DocumentAI usage digest list." in footer
    # The link shows its URL
    assert "View usage in the admin console at <a" in body
    assert ">https://app.example.com/#usage</a>." in body
    # The old dashboard-style layout is gone
    assert "text-transform: uppercase" not in html
    assert "*" not in html.split("<body", 1)[1]

    text = kwargs["text_body"]
    assert "Dec 15: 61 docs, 63 pages, $2.40" in text
    assert "Month to date (Dec 1-15): 861 docs, 983 pages, $13.40" in text
    assert "gsa-idp-demo: 56 docs, 56 pages, $2.17" in text
    assert "View usage in the admin console at https://app.example.com/#usage." in text
    assert text.startswith("Daily usage for Tuesday, December 15, 2026 (UTC)\n")
    assert "Costs are estimates" not in text
    assert text.index("View usage") < text.index("digest list")
    assert "usage digest list" in text


@freeze_time("2026-12-01 13:05:00")
def test_month_line_on_last_day_covers_whole_month(s3, send):
    _put_daily_file(s3, "2026-11-30", "stats.json", _make_usage_stats(1, 1, 0.5))
    _put_daily_file(
        s3, "2026-11-30", "tenant=t1/stats.json", _make_usage_stats(1, 1, 0.5, tenant_id="t1")
    )
    assert _run_digest() == DigestStatus.SENT
    html = send.call_args.kwargs["html_body"]
    assert _has_table_row(html, "Month to date (Nov 1-30)", "1", "1", "$0.50")


@freeze_time("2026-12-02 13:05:00")
def test_first_day_of_month_shows_only_day_row(s3, send):
    # Month to date would repeat the day's numbers, so it is left out on the 1st
    _put_daily_file(s3, "2026-12-01", "stats.json", _make_usage_stats(2, 3, 0.5))
    _put_daily_file(
        s3, "2026-12-01", "tenant=t1/stats.json", _make_usage_stats(2, 3, 0.5, tenant_id="t1")
    )
    assert _run_digest() == DigestStatus.SENT
    html = send.call_args.kwargs["html_body"]
    assert _has_table_row(html, "Dec 1", "2", "3", "$0.50")
    assert "Month to date" not in html
    assert "Month to date" not in send.call_args.kwargs["text_body"]


@freeze_time(DIGEST_SEND_TIME)
def test_top_tenants_capped_with_more_line(s3, send):
    tenants = [_make_usage_stats(10 - i, 1, 0.01, tenant_id=f"t{i}") for i in range(7)]
    _write_daily_report(s3, tenants)
    assert _run_digest() == DigestStatus.SENT
    html = send.call_args.kwargs["html_body"]
    assert "t4" in html
    assert ">t5<" not in html
    assert "Plus 2 additional tenants." in html
    assert "Plus 2 additional tenants." in send.call_args.kwargs["text_body"]
    # The heading says "Top 5" only because the list is cut off
    assert _has_table_row(html, "Top 5 tenants (December 15)", "Docs", "Pages", "Est. cost")
    assert "Top 5 tenants (December 15):" in send.call_args.kwargs["text_body"]


@freeze_time(DIGEST_SEND_TIME)
def test_tenant_heading_without_top_n_when_all_tenants_fit(s3, send):
    tenants = [_make_usage_stats(10 - i, 1, 0.01, tenant_id=f"t{i}") for i in range(5)]
    _write_daily_report(s3, tenants)
    assert _run_digest() == DigestStatus.SENT
    html = send.call_args.kwargs["html_body"]
    assert _has_table_row(html, "Tenant usage (December 15)", "Docs", "Pages", "Est. cost")
    assert "Top 5" not in html
    assert "additional tenant" not in html


##############################################################################
# Handler
##############################################################################


@pytest.mark.parametrize(
    ("event", "force", "date"),
    [
        ({}, False, None),
        (None, False, None),
        ({"force": "true"}, True, None),
        ({"force": True}, True, None),
        ({"force": "true", "date": "2026-12-15"}, True, "2026-12-15"),
        ({"date": ""}, False, None),
    ],
)
def test_handler_event_fields(event, force, date):
    with patch(
        "documentai_api.jobs.usage_digest.handler.main",
        return_value={"digest_status": DigestStatus.SENT},
    ) as mock_main:
        handler(event, None)
    mock_main.assert_called_once_with(force=force, date=date, frequency=None, to=None)


def test_handler_test_send_fields(mocker):
    mocker.patch("documentai_api.jobs.usage_digest.handler.is_recipient", return_value=True)
    with patch(
        "documentai_api.jobs.usage_digest.handler.main",
        return_value={"digest_status": DigestStatus.SENT},
    ) as mock_main:
        handler({"to": " Me@Example.com ", "frequency": "weekly"}, None)
    mock_main.assert_called_once_with(
        force=False, date=None, frequency=DigestFrequency.WEEKLY, to="me@example.com"
    )


@pytest.mark.parametrize(
    ("event", "message"),
    [
        ({"frequency": "weekly"}, "also pass to"),  # a test send needs an address
        ({"to": "me@example.com", "frequency": "yearly"}, "not a valid"),
    ],
)
def test_handler_rejects_bad_test_send_fields(event, message, mocker):
    mocker.patch("documentai_api.jobs.usage_digest.handler.is_recipient", return_value=True)
    with (
        patch("documentai_api.jobs.usage_digest.handler.main") as mock_main,
        pytest.raises(ValueError, match=message),
    ):
        handler(event, None)
    mock_main.assert_not_called()


def test_handler_rejects_test_send_to_a_non_recipient(mocker):
    mocker.patch("documentai_api.jobs.usage_digest.handler.is_recipient", return_value=False)
    with (
        patch("documentai_api.jobs.usage_digest.handler.main") as mock_main,
        pytest.raises(ValueError, match="existing notification recipient"),
    ):
        handler({"to": "stranger@example.com"}, None)
    mock_main.assert_not_called()


def test_is_recipient_looks_up_by_email(mocker):
    get = mocker.patch(f"{_MAIN}._recipients_table.get_by_email")
    get.return_value = {"email": "me@example.com"}
    assert is_recipient("me@example.com") is True
    get.return_value = None
    assert is_recipient("stranger@example.com") is False


##############################################################################
# CLI
##############################################################################


@pytest.mark.parametrize(
    ("args", "force", "date"),
    [
        ([], True, None),
        (["--respect-schedule"], False, None),
        (["--date", "2026-12-15"], True, "2026-12-15"),
    ],
)
@freeze_time("2026-12-17 02:00:00")
def test_cli_passes_options(args, force, date):
    with patch(f"{_MAIN}.main", return_value={"digest_status": DigestStatus.SENT}) as mock_main:
        result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    mock_main.assert_called_once_with(force=force, date=date, frequency=None, to=None)


@pytest.mark.parametrize(
    "args",
    [
        ["--date", "2026-12-17"],
        ["--date", "bad"],
        ["--date", "2026-12-15", "--respect-schedule"],
        ["--frequency", "weekly"],  # a test send needs an address
        ["--to", "not-an-email"],
        ["--to", "me@example.com", "--respect-schedule"],
    ],
)
@freeze_time("2026-12-17 02:00:00")
def test_cli_rejects_bad_date_options(args):
    with patch(f"{_MAIN}.main") as mock_main:
        result = CliRunner().invoke(app, args)
    assert result.exit_code == 2
    mock_main.assert_not_called()


@pytest.mark.parametrize(
    ("args", "frequency", "to"),
    [
        (["--to", "me@example.com"], None, "me@example.com"),
        (
            ["--frequency", "weekly", "--to", "me@example.com"],
            DigestFrequency.WEEKLY,
            "me@example.com",
        ),
    ],
)
def test_cli_passes_test_send_options(args, frequency, to):
    with patch(f"{_MAIN}.main", return_value={"digest_status": DigestStatus.SENT}) as mock_main:
        result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    mock_main.assert_called_once_with(force=True, date=None, frequency=frequency, to=to)


##############################################################################
# Test send (--to)
##############################################################################


@freeze_time(DIGEST_SEND_TIME)
def test_test_send_emails_only_the_address_for_the_frequency(s3, send, recipients):
    _write_daily_report(s3)

    result = main(force=True, frequency=DigestFrequency.WEEKLY, to="me@example.com")

    assert result["digest_status"] == DigestStatus.SENT
    assert [c.kwargs["recipient"] for c in send.call_args_list] == ["me@example.com"]
    assert send.call_args.kwargs["subject"] == "DocumentAI weekly digest - Dec 9-15, 2026"
    recipients.assert_not_called()


@freeze_time(DIGEST_SEND_TIME)
def test_test_send_defaults_to_daily(s3, send):
    _write_daily_report(s3)

    main(force=True, to="me@example.com")

    assert send.call_args.kwargs["subject"] == "DocumentAI daily digest - Dec 15, 2026"


@freeze_time("2026-12-16 02:00:00")  # before the send hour
def test_test_send_ignores_the_send_time(s3, send):
    _write_daily_report(s3)

    assert main(force=True, to="me@example.com")["digest_status"] == DigestStatus.SENT


@freeze_time(DIGEST_SEND_TIME)
def test_test_send_leaves_markers_alone(s3, send):
    _write_daily_report(s3)

    main(force=True, frequency=DigestFrequency.WEEKLY, to="me@example.com")

    assert not _marker_at(s3, YESTERDAY, "digest-sent-weekly")
    # ...and an existing marker doesn't stop a test send
    _put_daily_file(s3, YESTERDAY, "digest-sent-weekly", {})
    send.reset_mock()
    main(force=True, frequency=DigestFrequency.WEEKLY, to="me@example.com")
    assert send.call_count == 1


@freeze_time(DIGEST_SEND_TIME)
def test_test_send_reports_pending_when_report_missing(s3, send):
    assert main(force=True, to="me@example.com")["digest_status"] == (
        DigestStatus.SKIPPED_REPORT_PENDING
    )
    send.assert_not_called()
