"""Daily usage digest: email yesterday's usage summary at the configured local time.

Runs hourly. It reads the files the usage-report job writes at 06:00 UTC, so it needs no
Athena access. The digest for the previous UTC day goes out on the first run at or after
the configured local hour once that day's report files exist, at most once per date: a
conditional S3 marker (IfNoneMatch="*") guards against duplicate sends across runs and retries.

A day with no activity still sends, with zeros, so a quiet day can't be mistaken for a
broken digest. The usage-report job writes no daily files for such a day, so the monthly
report.json being rewritten after the day ended is what shows the day is covered.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import formataddr
from typing import Any
from zoneinfo import ZoneInfo

from botocore.exceptions import ClientError

from documentai_api.config.env import get_env_config
from documentai_api.constants.email import (
    SENDER_DISPLAY_NAME,
    DigestStatus,
    EmailTemplate,
    UsageDigestDefaults,
)
from documentai_api.constants.metrics import (
    METRICS_USAGE_REPORT_DAILY_S3_PREFIX,
    METRICS_USAGE_REPORT_S3_PREFIX,
)
from documentai_api.dtos.usage_stats import UsageStats
from documentai_api.logging import get_logger
from documentai_api.schemas.notification_recipients import (
    NotificationRecipientRecord,
    NotificationRecipientsTable,
)
from documentai_api.services import ses as ses_service
from documentai_api.services.aws_client_factory import AWSClientFactory
from documentai_api.utils.digest_schedule import get_digest_schedule
from documentai_api.utils.email import _render

logger = get_logger(__name__)

_MARKER_SUFFIX = "digest-sent"
_FOOTER_REASON = (
    "You are receiving this because your address is on the DocumentAI usage digest list."
)


@dataclass
class DigestData:
    date: str
    day: UsageStats
    month_to_date: UsageStats
    tenants: list[dict[str, Any]]


def _format_cost(value: float) -> str:
    """Dollar amount to 2 decimals; 4 for sub-cent amounts so small costs don't read as $0.00."""
    if value and abs(value) < 0.01:
        return f"${value:.4f}"
    return f"${value:,.2f}"


def _count(n: int, word: str) -> str:
    return f"{n:,} {word if n == 1 else word + 's'}"


def _daily_key(date_str: str, name: str) -> str:
    return f"{METRICS_USAGE_REPORT_DAILY_S3_PREFIX}={date_str}/{name}"


def _marker_key(date_str: str) -> str:
    return _daily_key(date_str, _MARKER_SUFFIX)


def _marker_exists(bucket: str, date_str: str) -> bool:
    try:
        AWSClientFactory.get_s3_client().head_object(Bucket=bucket, Key=_marker_key(date_str))
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def _write_marker(bucket: str, date_str: str) -> bool:
    """Write the sent marker with IfNoneMatch='*'. Returns False if it already exists."""
    try:
        AWSClientFactory.get_s3_client().put_object(
            Bucket=bucket, Key=_marker_key(date_str), Body=b"", IfNoneMatch="*"
        )
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] in ("PreconditionFailed", "ConditionalRequestConflict"):
            return False
        raise


def _delete_marker(bucket: str, date_str: str) -> None:
    try:
        AWSClientFactory.get_s3_client().delete_object(Bucket=bucket, Key=_marker_key(date_str))
    except Exception:
        logger.exception("Usage digest: failed to delete marker after send failure")


def _read_json(bucket: str, key: str) -> dict[str, Any] | None:
    try:
        obj = AWSClientFactory.get_s3_client().get_object(Bucket=bucket, Key=key)
    except ClientError as e:
        if e.response["Error"]["Code"] in ("NoSuchKey", "404"):
            return None
        raise
    data: dict[str, Any] = json.loads(obj["Body"].read())
    return data


def _report_covers(bucket: str, date_str: str) -> bool:
    """True if the monthly report for the date's month was written after that UTC day ended."""
    key = f"{METRICS_USAGE_REPORT_S3_PREFIX}={date_str[:7]}/report.json"
    try:
        head = AWSClientFactory.get_s3_client().head_object(Bucket=bucket, Key=key)
    except ClientError as e:
        if e.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return False
        raise
    day_end = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=UTC) + timedelta(days=1)
    last_modified: datetime = head["LastModified"]
    return last_modified >= day_end


def _load_digest_data(bucket: str, date_str: str) -> DigestData | None:
    """Read the usage-report files for a date. None if that date's report isn't written yet."""
    day_raw = _read_json(bucket, _daily_key(date_str, "stats.json"))
    # No daily file: either the report hasn't run yet, or it ran and the day had no activity
    if day_raw is None and not _report_covers(bucket, date_str):
        return None
    day = UsageStats.from_dict(day_raw) if day_raw is not None else UsageStats()

    s3 = AWSClientFactory.get_s3_client()
    tenants: list[dict[str, Any]] = []
    for page in s3.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix=_daily_key(date_str, "tenant=")
    ):
        for obj in page.get("Contents", []):
            if obj["Key"].endswith("/stats.json"):
                row = _read_json(bucket, obj["Key"])
                if row is not None:
                    tenants.append(row)

    # Month to date from the daily totals, so it always agrees with the day's own numbers
    month, day_of_month = date_str[:7], int(date_str[8:10])
    earlier_days = [
        _read_json(bucket, _daily_key(f"{month}-{d:02d}", "stats.json"))
        for d in range(1, day_of_month)
    ]
    month_to_date = UsageStats.sum(
        UsageStats.from_dict(raw) for raw in [*earlier_days, day_raw] if raw is not None
    )

    return DigestData(date=date_str, day=day, month_to_date=month_to_date, tenants=tenants)


_recipients_table = NotificationRecipientsTable()


def _get_recipients() -> list[str]:
    return [
        r[NotificationRecipientRecord.EMAIL]
        for r in _recipients_table.get_by_notification_type(
            NotificationRecipientRecord.SEND_USAGE_REPORT_NOTIFICATIONS
        )
    ]


def _row(label: str, records: int, pages: int, cost: float) -> dict[str, str]:
    return {
        "label": label,
        "records": f"{records:,}",
        "pages": f"{pages:,}",
        "cost": _format_cost(cost),
    }


def _text_row(row: dict[str, str]) -> str:
    return f"  {row['label']}: {row['records']} docs, {row['pages']} pages, {row['cost']}"


def _render_digest(data: DigestData) -> tuple[str, str, str]:
    """Return (subject, html_body, text_body)."""
    config = get_env_config()
    day = datetime.strptime(data.date, "%Y-%m-%d")
    date_long = f"{day:%A}, {day:%B} {day.day}, {day.year}"
    date_short = f"{day:%b} {day.day}, {day.year}"
    # The heading carries the year, so rows use the short date: "Dec 15", and the month row
    # covers the 1st through the digest date: "Month to date (Dec 1-15)". On the 1st the two
    # would be identical, so only the day row is shown.
    d, m = data.day, data.month_to_date
    summary = [
        _row(f"{day:%b} {day.day}", d.total_records, d.total_pages_received, d.total_estimated_cost)
    ]
    if day.day > 1:
        summary.append(
            _row(
                f"Month to date ({day:%b} 1-{day.day})",
                m.total_records,
                m.total_pages_received,
                m.total_estimated_cost,
            )
        )

    ranked = sorted(data.tenants, key=lambda r: int(r.get("total_records") or 0), reverse=True)
    top = ranked[: UsageDigestDefaults.TOP_TENANTS]
    tenants = [
        _row(
            str(r.get("tenant_id", "")),
            int(r.get("total_records") or 0),
            int(r.get("total_pages_received") or 0),
            float(r.get("total_estimated_cost") or 0),
        )
        for r in top
    ]
    more_tenants = len(ranked) - len(top)
    usage_url = f"{config.app_base_url.rstrip('/')}/#usage"
    # Say "Top N" only when the list is cut off; on a quiet day it would overstate the count
    tenant_label = f"Top {len(top)} tenants" if more_tenants else "Tenant usage"
    tenant_heading = f"{tenant_label} ({day:%B} {day.day})"
    no_activity = f"No documents were processed on {day:%B} {day.day}."

    # The report is built on UTC days; the column header "Est. cost" carries the estimate caveat
    heading = f"Daily usage for {date_long} (UTC)"
    subject = f"DocumentAI daily digest - {date_short}"
    html_body = _render(
        EmailTemplate.USAGE_DIGEST,
        subject=subject,
        heading=heading,
        summary=summary,
        tenants=tenants,
        tenant_heading=tenant_heading,
        no_activity=no_activity,
        more_tenants=more_tenants,
        usage_url=usage_url,
        footer_reason=_FOOTER_REASON,
        app_base_url=config.app_base_url,
    )

    if tenants:
        tenant_lines = [f"{tenant_heading}:", *[_text_row(t) for t in tenants]]
        if more_tenants:
            tenant_lines.append(f"  Plus {_count(more_tenants, 'additional tenant')}.")
    else:
        tenant_lines = [no_activity]
    text_body = "\n".join(
        [
            heading,
            "",
            "Summary:",
            *[_text_row(r) for r in summary],
            "",
            *tenant_lines,
            "",
            f"View usage in the admin console at {usage_url}.",
            "",
            _FOOTER_REASON,
            "",
        ]
    )
    return subject, html_body, text_body


def _send(subject: str, html_body: str, text_body: str, recipients: list[str]) -> list[str]:
    """Send to each recipient; return the addresses that failed."""
    config = get_env_config()
    sender = formataddr((SENDER_DISPLAY_NAME, config.ses_sender))  # type: ignore[arg-type]
    failed: list[str] = []
    for recipient in recipients:
        try:
            ses_service.send_email(
                sender=sender,
                recipient=recipient,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
            )
        except Exception:
            logger.exception("Usage digest: failed to send to a recipient")
            failed.append(recipient)
    return failed


def _is_due(now: datetime) -> bool:
    schedule = get_digest_schedule()
    local = now.astimezone(ZoneInfo(schedule.timezone))
    return local.hour >= schedule.hour


def parse_digest_date(value: str) -> str:
    """Validate a manual digest date: YYYY-MM-DD, a completed UTC day (yesterday or earlier)."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(f"date must be YYYY-MM-DD, got {value!r}")
    try:
        day = datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise ValueError(f"date is not a valid calendar date: {value!r}") from None
    if day >= datetime.now(UTC).date():
        raise ValueError(f"date must be a completed UTC day (yesterday or earlier), got {value}")
    return value


def run_digest(
    bucket: str, force: bool = False, date_str: str | None = None
) -> tuple[DigestStatus, str]:
    """Send the digest for the previous UTC day if it is due. Returns (status, date).

    `force` (manual runs) ignores the send time and an existing marker, and records the
    marker afterwards so a scheduled run doesn't send the same date again. `date_str` picks
    another completed UTC day and implies `force`.
    """
    now = datetime.now(UTC)
    if date_str is not None:
        date_str = parse_digest_date(date_str)
        force = True
    else:
        date_str = (now - timedelta(days=1)).strftime("%Y-%m-%d")

    config = get_env_config()
    if not config.ses_enabled or not config.ses_sender:
        return DigestStatus.SKIPPED_NOT_CONFIGURED, date_str

    if not force:
        if not _is_due(now):
            return DigestStatus.SKIPPED_NOT_DUE, date_str
        if _marker_exists(bucket, date_str):
            return DigestStatus.SKIPPED_ALREADY_SENT, date_str

    recipients = _get_recipients()
    if not recipients:
        return DigestStatus.SKIPPED_NOT_CONFIGURED, date_str

    data = _load_digest_data(bucket, date_str)
    if data is None:
        logger.info(f"Usage digest: report for {date_str} not written yet, will retry next run")
        return DigestStatus.SKIPPED_REPORT_PENDING, date_str

    claimed = False
    if not force:
        if not _write_marker(bucket, date_str):
            return DigestStatus.SKIPPED_ALREADY_SENT, date_str
        claimed = True

    try:
        subject, html_body, text_body = _render_digest(data)
    except Exception:
        logger.exception("Usage digest: render failed, deleting marker so the next run retries")
        if claimed:
            _delete_marker(bucket, date_str)
        raise

    failed = _send(subject, html_body, text_body, recipients)
    sent_count = len(recipients) - len(failed)
    logger.info(f"Usage digest for {date_str}: {sent_count} sent, {len(failed)} failed")

    if failed and sent_count == 0:
        logger.error("Usage digest: all sends failed, deleting marker so the next run retries")
        if claimed:
            _delete_marker(bucket, date_str)
        return DigestStatus.FAILED, date_str
    if failed:
        logger.error(
            f"Usage digest: partial failure - {sent_count}/{len(recipients)} delivered, "
            "marker kept to avoid duplicates"
        )
        return DigestStatus.FAILED, date_str

    if force:
        _write_marker(bucket, date_str)
    return DigestStatus.SENT, date_str


def main(force: bool = False, date: str | None = None) -> dict[str, Any]:
    bucket = get_env_config().ddb_export_bucket_name
    if not bucket:
        raise ValueError("DDB_EXPORT_BUCKET_NAME not configured")

    status, date_str = run_digest(bucket, force=force, date_str=date)
    logger.info(f"Usage digest for {date_str}: {status}")
    return {"statusCode": 200, "date": date_str, "digest_status": str(status)}
