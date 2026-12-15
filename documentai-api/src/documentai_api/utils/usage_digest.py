"""Daily usage digest: build and send a summary email for yesterday's activity.

Called from the usage_report job after daily files are written. A conditional
S3 marker (IfNoneMatch="*") prevents duplicate sends across the current-month
and previous-month schedule rules and across Lambda retries.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import formataddr
from typing import Any

from botocore.exceptions import ClientError

from documentai_api.config.env import get_env_config
from documentai_api.constants.email import SENDER_DISPLAY_NAME, EmailTemplate
from documentai_api.constants.metrics import METRICS_USAGE_REPORT_DAILY_S3_PREFIX
from documentai_api.logging import get_logger
from documentai_api.schemas.notification_recipients import (
    NotificationRecipientRecord,
    NotificationRecipientsTable,
)
from documentai_api.services import ses as ses_service
from documentai_api.services.aws_client_factory import AWSClientFactory
from documentai_api.utils.email import _render

logger = get_logger(__name__)

_TOP_N = 5
_MARKER_SUFFIX = "digest-sent"


def _format_cost(value: float) -> str:
    """Dollar amount to 2 decimals; 4 for sub-cent amounts so small costs don't read as $0.00."""
    if value and abs(value) < 0.01:
        return f"${value:.4f}"
    return f"${value:,.2f}"


def _marker_key(date_str: str) -> str:
    return f"{METRICS_USAGE_REPORT_DAILY_S3_PREFIX}={date_str}/{_MARKER_SUFFIX}"


def _write_marker(bucket: str, date_str: str) -> bool:
    """Write the digest-sent marker with IfNoneMatch='*'. Returns True if written, False if already exists."""
    try:
        AWSClientFactory.get_s3_client().put_object(
            Bucket=bucket,
            Key=_marker_key(date_str),
            Body=b"",
            IfNoneMatch="*",
        )
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] in ("PreconditionFailed", "ConditionalRequestConflict"):
            return False
        raise


_recipients_table = NotificationRecipientsTable()


def _get_recipients() -> list[str]:
    try:
        return [
            r[NotificationRecipientRecord.EMAIL]
            for r in _recipients_table.get_by_notification_type(
                NotificationRecipientRecord.SEND_USAGE_REPORT_NOTIFICATIONS
            )
        ]
    except Exception:
        logger.exception("Failed to read usage report recipients from DDB")
        raise


def _build_and_send(
    date_str: str,
    yesterday_rows: list[dict[str, Any]],
    daily_data: dict[str, list[dict[str, Any]]],
    recipients: list[str],
) -> tuple[int, list[str]]:
    config = get_env_config()

    yesterday_records = sum(int(r.get("total_records") or 0) for r in yesterday_rows)
    yesterday_pages = sum(int(r.get("total_pages_received") or 0) for r in yesterday_rows)
    yesterday_cost = sum(float(r.get("total_estimated_cost") or 0) for r in yesterday_rows)

    mtd_records = sum(
        int(r.get("total_records") or 0) for rows in daily_data.values() for r in rows
    )
    mtd_cost = sum(
        float(r.get("total_estimated_cost") or 0) for rows in daily_data.values() for r in rows
    )

    top_tenants = [
        {
            "tenant_id": r["tenant_id"],
            "total_records": int(r.get("total_records") or 0),
            "cost": _format_cost(float(r.get("total_estimated_cost") or 0)),
        }
        for r in sorted(
            yesterday_rows, key=lambda x: int(x.get("total_records") or 0), reverse=True
        )[:_TOP_N]
    ]

    day = datetime.strptime(date_str, "%Y-%m-%d")
    date_long = f"{day:%A}, {day:%B} {day.day}, {day.year}"
    date_short = f"{day:%b} {day.day}"
    month_label = f"{day:%B %Y}"
    subject = f"DocumentAI daily digest - {date_short}, {day.year}"
    html_body = _render(
        EmailTemplate.USAGE_DIGEST,
        subject=subject,
        date_long=date_long,
        date_short=date_short,
        month_label=month_label,
        yesterday_records=f"{yesterday_records:,}",
        yesterday_pages=f"{yesterday_pages:,}",
        yesterday_cost=_format_cost(yesterday_cost),
        mtd_records=f"{mtd_records:,}",
        mtd_cost=_format_cost(mtd_cost),
        top_tenants=top_tenants,
        app_base_url=config.app_base_url,
    )
    text_body = (
        f"DocumentAI daily digest - {date_long} (UTC)\n\n"
        f"Activity on {date_short}: {yesterday_records:,} documents, {yesterday_pages:,} pages, "
        f"{_format_cost(yesterday_cost)}* est. cost\n"
        f"Month to date ({month_label}): {mtd_records:,} documents, "
        f"{_format_cost(mtd_cost)}* est. cost\n\n"
        "* Costs are estimates based on model pricing at time of processing.\n"
        "You are receiving this because your address is on the DocumentAI usage digest list.\n"
    )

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
            logger.exception(f"Usage digest: failed to send to {recipient}")
            failed.append(recipient)
    sent_count = len(recipients) - len(failed)
    logger.info(f"Usage digest sent for {date_str}: {sent_count} sent, {len(failed)} failed")
    return sent_count, failed


def send_digest(
    bucket: str,
    daily_data: dict[str, list[dict[str, Any]]],
    force: bool = False,
) -> str:
    """Send the daily digest for yesterday if there was activity and it hasn't been sent yet.

    `force` (manual runs) ignores an existing sent-marker so the digest can be resent; the
    marker is still recorded afterwards so the scheduled run doesn't send it again.

    Returns one of: "sent", "skipped_no_activity", "skipped_already_sent",
    "skipped_not_configured", "failed".
    Never raises.
    """
    try:
        config = get_env_config()
        if not config.ses_enabled or not config.ses_sender:
            return "skipped_not_configured"

        recipients = _get_recipients()
        if not recipients:
            return "skipped_not_configured"

        yesterday = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%d")
        yesterday_rows = daily_data.get(yesterday, [])
        total_records = sum(int(r.get("total_records") or 0) for r in yesterday_rows)

        if total_records == 0:
            logger.info(f"Usage digest: no activity on {yesterday}, skipping")
            return "skipped_no_activity"

        claimed = False
        if not force:
            if not _write_marker(bucket, yesterday):
                logger.info(f"Usage digest: marker already exists for {yesterday}, skipping")
                return "skipped_already_sent"
            claimed = True

        try:
            sent_count, failed = _build_and_send(yesterday, yesterday_rows, daily_data, recipients)
        except Exception:
            # Render or unexpected error - nothing was delivered, safe to delete marker.
            logger.exception("Usage digest: send failed, deleting marker so next run can retry")
            if claimed:
                try:
                    AWSClientFactory.get_s3_client().delete_object(
                        Bucket=bucket, Key=_marker_key(yesterday)
                    )
                except Exception:
                    logger.exception("Usage digest: failed to delete marker after send failure")
            return "failed"
        if failed:
            if sent_count == 0:
                # Nothing delivered - delete marker so a manual rerun can retry.
                logger.error("Usage digest: all sends failed, deleting marker for retry")
                if claimed:
                    try:
                        AWSClientFactory.get_s3_client().delete_object(
                            Bucket=bucket, Key=_marker_key(yesterday)
                        )
                    except Exception:
                        logger.exception(
                            "Usage digest: failed to delete marker after total send failure"
                        )
            else:
                # Partial delivery - keep marker to avoid duplicates, log for manual follow-up.
                logger.error(
                    f"Usage digest: partial failure - {sent_count}/{len(recipients)} delivered, "
                    "marker kept to avoid duplicates"
                )
            return "failed"
        if force:
            # Forced resend: make sure the marker exists so the scheduled run doesn't send again.
            _write_marker(bucket, yesterday)
        return "sent"

    except Exception:
        logger.exception("Usage digest failed - report job continues")
        return "failed"
