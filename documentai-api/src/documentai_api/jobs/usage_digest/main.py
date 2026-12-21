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

import re
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from documentai_api.config.env import get_env_config
from documentai_api.constants.email import DigestStatus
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
from documentai_api.utils.digest_schedule import get_digest_schedule
from documentai_api.utils.s3 import (
    delete_object,
    get_json_object_or_none,
    get_last_modified_at_or_none,
    list_objects,
    object_exists,
    put_object_if_absent,
)
from documentai_api.utils.usage_digest import DigestData, send_usage_digest_email

logger = get_logger(__name__)

_MARKER_SUFFIX = "digest-sent"


def _daily_key(date_str: str, name: str) -> str:
    return f"{METRICS_USAGE_REPORT_DAILY_S3_PREFIX}={date_str}/{name}"


def _marker_key(date_str: str) -> str:
    return _daily_key(date_str, _MARKER_SUFFIX)


def _marker_exists(bucket: str, date_str: str) -> bool:
    return object_exists(bucket, _marker_key(date_str))


def _write_marker(bucket: str, date_str: str) -> bool:
    """Write the sent marker with IfNoneMatch='*'. Returns False if it already exists."""
    return put_object_if_absent(bucket, _marker_key(date_str))


def _delete_marker(bucket: str, date_str: str) -> None:
    try:
        delete_object(bucket, _marker_key(date_str))
    except Exception:
        logger.exception("Usage digest: failed to delete marker after send failure")


def _report_covers(bucket: str, date_str: str) -> bool:
    """True if the monthly report for the date's month was written after that UTC day ended."""
    key = f"{METRICS_USAGE_REPORT_S3_PREFIX}={date_str[:7]}/report.json"
    last_modified = get_last_modified_at_or_none(bucket, key)
    if last_modified is None:
        return False
    day_end = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=UTC) + timedelta(days=1)
    return last_modified >= day_end


def _load_digest_data(bucket: str, date_str: str) -> DigestData | None:
    """Read the usage-report files for a date. None if that date's report isn't written yet."""
    day_raw = get_json_object_or_none(bucket, _daily_key(date_str, "stats.json"))
    # No daily file: either the report hasn't run yet, or it ran and the day had no activity
    if day_raw is None and not _report_covers(bucket, date_str):
        return None
    day = UsageStats.from_dict(day_raw) if day_raw is not None else UsageStats()

    tenants: list[dict[str, Any]] = []
    for obj in list_objects(bucket, _daily_key(date_str, "tenant="), suffix_filter="/stats.json"):
        row = get_json_object_or_none(bucket, obj["Key"])
        if row is not None:
            tenants.append(row)

    # Month to date from the daily totals, so it always agrees with the day's own numbers
    month, day_of_month = date_str[:7], int(date_str[8:10])
    earlier_days = [
        get_json_object_or_none(bucket, _daily_key(f"{month}-{d:02d}", "stats.json"))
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
        failed = send_usage_digest_email(recipients, data)
    except Exception:
        logger.exception("Usage digest: render failed, deleting marker so the next run retries")
        if claimed:
            _delete_marker(bucket, date_str)
        raise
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
