"""Usage digest: email the daily, weekly and monthly usage summaries at the configured local time.

Runs hourly. It reads the files the usage-report job writes at 06:00 UTC, so it needs no
Athena access. The digest for the previous UTC day goes out on the first run at or after
the configured local hour once that day's report files exist, at most once per date and
frequency: a conditional S3 marker (IfNoneMatch="*") guards against duplicate sends across runs and retries.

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
from documentai_api.constants.email import DigestFrequency, DigestStatus
from documentai_api.constants.metrics import (
    METRICS_USAGE_REPORT_DAILY_S3_PREFIX,
    METRICS_USAGE_REPORT_S3_PREFIX,
)
from documentai_api.dtos.usage_stats import UsageStats
from documentai_api.logging import get_logger
from documentai_api.models.settings import UsageDigestSchedule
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


def _marker_key(date_str: str, frequency: DigestFrequency = DigestFrequency.DAILY) -> str:
    # Daily keeps the original name so markers written before frequencies existed still count.
    name = _MARKER_SUFFIX if frequency == DigestFrequency.DAILY else f"{_MARKER_SUFFIX}-{frequency}"
    return _daily_key(date_str, name)


def _marker_exists(
    bucket: str, date_str: str, frequency: DigestFrequency = DigestFrequency.DAILY
) -> bool:
    return object_exists(bucket, _marker_key(date_str, frequency))


def _write_marker(
    bucket: str, date_str: str, frequency: DigestFrequency = DigestFrequency.DAILY
) -> bool:
    """Write the sent marker with IfNoneMatch='*'. Returns False if it already exists."""
    return put_object_if_absent(bucket, _marker_key(date_str, frequency))


def _delete_marker(
    bucket: str, date_str: str, frequency: DigestFrequency = DigestFrequency.DAILY
) -> None:
    try:
        delete_object(bucket, _marker_key(date_str, frequency))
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


def _window_dates(frequency: DigestFrequency, end_date: str) -> list[str]:
    """UTC dates a digest covers, ending at end_date: 1 day, the last 7 days, or the month so far."""
    end = datetime.strptime(end_date, "%Y-%m-%d").date()
    if frequency == DigestFrequency.WEEKLY:
        start = end - timedelta(days=6)
    elif frequency == DigestFrequency.MONTHLY:
        start = end.replace(day=1)
    else:
        start = end
    return [(start + timedelta(days=n)).isoformat() for n in range((end - start).days + 1)]


def _load_day(
    bucket: str, date_str: str, *, require_covered: bool
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]] | None:
    """Read one day's global stats and per-tenant rows.

    None if the day's report isn't written yet. A missing stats file is a zero day (None
    stats) once the monthly report covers it; with require_covered=False it is always one.
    """
    day_raw = get_json_object_or_none(bucket, _daily_key(date_str, "stats.json"))
    # No daily file: either the report hasn't run yet, or it ran and the day had no activity
    if day_raw is None and require_covered and not _report_covers(bucket, date_str):
        return None
    tenants: list[dict[str, Any]] = []
    for obj in list_objects(bucket, _daily_key(date_str, "tenant="), suffix_filter="/stats.json"):
        row = get_json_object_or_none(bucket, obj["Key"])
        if row is not None:
            tenants.append(row)
    return day_raw, tenants


def _merge_tenants(per_day: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Sum each tenant's rows across days."""
    merged: dict[str, dict[str, Any]] = {}
    for rows in per_day:
        for row in rows:
            tenant_id = str(row.get("tenant_id", ""))
            total = merged.setdefault(
                tenant_id,
                {
                    "tenant_id": tenant_id,
                    "total_records": 0,
                    "total_pages_received": 0,
                    "total_estimated_cost": 0.0,
                },
            )
            total["total_records"] += int(row.get("total_records") or 0)
            total["total_pages_received"] += int(row.get("total_pages_received") or 0)
            total["total_estimated_cost"] = round(
                total["total_estimated_cost"] + float(row.get("total_estimated_cost") or 0), 6
            )
    return list(merged.values())


def _load_digest_data(
    bucket: str, date_str: str, frequency: DigestFrequency = DigestFrequency.DAILY
) -> DigestData | None:
    """Read the usage-report files a digest covers. None if the final day isn't written yet.

    Only the last day must be covered by the report; an earlier day with no files counts as a
    zero day, so a window reaching back before the report existed doesn't wait forever.
    """
    dates = _window_dates(frequency, date_str)
    days = []
    for d in dates:
        loaded = _load_day(bucket, d, require_covered=d == date_str)
        if loaded is None:
            return None
        days.append(loaded)

    day_raws = [raw for raw, _ in days]
    period = UsageStats.sum(UsageStats.from_dict(raw) for raw in day_raws if raw is not None)

    # Month to date from the daily totals, so it always agrees with the period's own numbers
    month, day_of_month = date_str[:7], int(date_str[8:10])
    earlier_days = [
        get_json_object_or_none(bucket, _daily_key(f"{month}-{d:02d}", "stats.json"))
        for d in range(1, day_of_month)
    ]
    month_to_date = UsageStats.sum(
        UsageStats.from_dict(raw) for raw in [*earlier_days, day_raws[-1]] if raw is not None
    )

    return DigestData(
        date=date_str,
        period=period,
        month_to_date=month_to_date,
        tenants=_merge_tenants([tenants for _, tenants in days]),
        frequency=frequency,
        start_date=dates[0],
    )


_recipients_table = NotificationRecipientsTable()


def _is_frequency_due(frequency: str, digest_day: int | None, local_date: datetime) -> bool:
    """True if a recipient with this frequency should receive today's digest."""
    if frequency == DigestFrequency.WEEKLY:
        return local_date.weekday() == (digest_day if digest_day is not None else 0)
    if frequency == DigestFrequency.MONTHLY:
        return local_date.day == 1
    return True  # daily (default)


def _get_subscribers() -> list[dict[str, Any]]:
    """Every recipient with the usage digest turned on, whatever their frequency."""
    return _recipients_table.get_by_notification_type(
        NotificationRecipientRecord.SEND_USAGE_REPORT_NOTIFICATIONS
    )


def is_recipient(email: str) -> bool:
    """True if the address is on the notification recipients list."""
    return _recipients_table.get_by_email(email) is not None


def _group_due(
    subscribers: list[dict[str, Any]], local_date: datetime
) -> dict[DigestFrequency, list[str]]:
    """Subscribers due a digest today, grouped by frequency (each group gets its own email)."""
    groups: dict[DigestFrequency, list[str]] = {}
    for r in subscribers:
        raw = r.get(NotificationRecipientRecord.DIGEST_FREQUENCY, DigestFrequency.DAILY)
        try:
            frequency = DigestFrequency(raw)
        except ValueError:
            frequency = DigestFrequency.DAILY  # an unreadable value shouldn't silence the digest
        if _is_frequency_due(frequency, r.get(NotificationRecipientRecord.DIGEST_DAY), local_date):
            groups.setdefault(frequency, []).append(r[NotificationRecipientRecord.EMAIL])
    return groups


def _is_due(now: datetime, schedule: UsageDigestSchedule) -> bool:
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


# Highest first: the run's single reported status is the first of these any group returned.
_STATUS_PRIORITY = [
    DigestStatus.FAILED,
    DigestStatus.SENT,
    DigestStatus.SKIPPED_REPORT_PENDING,
    DigestStatus.SKIPPED_ALREADY_SENT,
]


def _send_group(
    bucket: str,
    date_str: str,
    frequency: DigestFrequency,
    recipients: list[str],
    force: bool,
    mark: bool = True,
) -> DigestStatus:
    """Send one frequency's digest to its recipients, guarded by that frequency's marker.

    mark=False (test sends) leaves the markers alone, so a test can't block the real send.
    """
    if not force and _marker_exists(bucket, date_str, frequency):
        return DigestStatus.SKIPPED_ALREADY_SENT

    data = _load_digest_data(bucket, date_str, frequency)
    if data is None:
        logger.info(
            f"Usage digest ({frequency}): report for {date_str} not written yet, "
            "will retry next run"
        )
        return DigestStatus.SKIPPED_REPORT_PENDING

    claimed = False
    if not force:
        if not _write_marker(bucket, date_str, frequency):
            return DigestStatus.SKIPPED_ALREADY_SENT
        claimed = True

    try:
        failed = send_usage_digest_email(recipients, data)
    except Exception:
        logger.exception("Usage digest: render failed, deleting marker so the next run retries")
        if claimed:
            _delete_marker(bucket, date_str, frequency)
        raise
    sent_count = len(recipients) - len(failed)
    logger.info(
        f"Usage digest ({frequency}) for {date_str}: {sent_count} sent, {len(failed)} failed"
    )

    if failed and sent_count == 0:
        logger.error("Usage digest: all sends failed, deleting marker so the next run retries")
        if claimed:
            _delete_marker(bucket, date_str, frequency)
        return DigestStatus.FAILED
    if failed:
        logger.error(
            f"Usage digest: partial failure - {sent_count}/{len(recipients)} delivered, "
            "marker kept to avoid duplicates"
        )
        return DigestStatus.FAILED

    if force and mark:
        _write_marker(bucket, date_str, frequency)
    return DigestStatus.SENT


def run_digest(
    bucket: str,
    force: bool = False,
    date_str: str | None = None,
    frequency: DigestFrequency | None = None,
    to: str | None = None,
) -> tuple[DigestStatus, str]:
    """Send the digests due for the previous UTC day. Returns (status, date).

    Daily recipients get that day, weekly recipients the 7 days ending then, and monthly
    recipients the month so far (the whole previous month on the 1st). Each frequency is
    sent as its own email with its own sent marker. `force` (manual runs) ignores the send
    time and existing markers, and records them afterwards so a scheduled run doesn't send
    the same date again. `date_str` picks another completed UTC day and implies `force`.

    `to` is a test send: one address gets the digest for `frequency` (daily if not given) now,
    ignoring the send time, the recipient list and the markers.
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

    if to is not None:
        status = _send_group(
            bucket, date_str, frequency or DigestFrequency.DAILY, [to], force=True, mark=False
        )
        return status, date_str

    schedule = get_digest_schedule()
    if not force and not _is_due(now, schedule):
        return DigestStatus.SKIPPED_NOT_DUE, date_str

    subscribers = _get_subscribers()
    if not subscribers:
        return DigestStatus.SKIPPED_NOT_CONFIGURED, date_str
    groups = _group_due(subscribers, now.astimezone(ZoneInfo(schedule.timezone)))
    if not groups:
        return DigestStatus.SKIPPED_NONE_DUE, date_str

    statuses = {
        _send_group(bucket, date_str, frequency, recipients, force)
        for frequency, recipients in groups.items()
    }
    return next(s for s in _STATUS_PRIORITY if s in statuses), date_str


def main(
    force: bool = False,
    date: str | None = None,
    frequency: DigestFrequency | None = None,
    to: str | None = None,
) -> dict[str, Any]:
    bucket = get_env_config().ddb_export_bucket_name
    if not bucket:
        raise ValueError("DDB_EXPORT_BUCKET_NAME not configured")

    status, date_str = run_digest(bucket, force=force, date_str=date, frequency=frequency, to=to)
    logger.info(f"Usage digest for {date_str}: {status}")
    return {"statusCode": 200, "date": date_str, "digest_status": str(status)}
