"""Usage digest - renders and sends the daily, weekly and monthly usage digest emails."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from email.utils import formataddr
from typing import Any

from documentai_api.config.env import get_env_config
from documentai_api.constants.email import (
    SENDER_DISPLAY_NAME,
    DigestFrequency,
    EmailTemplate,
    UsageDigestDefaults,
)
from documentai_api.dtos.usage_stats import UsageStats
from documentai_api.logging import get_logger
from documentai_api.services import ses as ses_service
from documentai_api.utils.email import _render as _render_template

logger = get_logger(__name__)

_FOOTER_REASON = (
    "You are receiving this because your address is on the DocumentAI usage digest list."
)


@dataclass
class DigestData:
    """What one digest email covers.

    `date` is the last UTC day covered; `start_date` the first (defaults to `date`, a single
    day). `period` and `tenants` are totals over that whole window, while `month_to_date`
    always runs from the 1st of `date`'s month.
    """

    date: str
    period: UsageStats
    month_to_date: UsageStats
    tenants: list[dict[str, Any]]
    frequency: DigestFrequency = DigestFrequency.DAILY
    start_date: str | None = None


def _format_cost(value: float) -> str:
    """Dollar amount to 2 decimals; 4 for sub-cent amounts so small costs don't read as $0.00."""
    if value and abs(value) < 0.01:
        return f"${value:.4f}"
    return f"${value:,.2f}"


def _count(n: int, word: str) -> str:
    return f"{n:,} {word if n == 1 else word + 's'}"


def _row(label: str, records: int, pages: int, cost: float) -> dict[str, str]:
    return {
        "label": label,
        "records": f"{records:,}",
        "pages": f"{pages:,}",
        "cost": _format_cost(cost),
    }


def _text_row(row: dict[str, str]) -> str:
    return f"  {row['label']}: {row['records']} docs, {row['pages']} pages, {row['cost']}"


def _range(start: datetime, end: datetime) -> str:
    """'Jan 1-7', or 'Dec 30-Jan 5' across a month boundary."""
    if (start.year, start.month) == (end.year, end.month):
        return f"{start:%b} {start.day}-{end.day}"
    return f"{start:%b} {start.day}-{end:%b} {end.day}"


def _render(data: DigestData) -> tuple[str, str, str]:
    config = get_env_config()
    day = datetime.strptime(data.date, "%Y-%m-%d")
    start = datetime.strptime(data.start_date or data.date, "%Y-%m-%d")
    p, m = data.period, data.month_to_date
    frequency = data.frequency

    # Rows use short dates ("Feb 5") to keep the table compact. The month row is skipped when
    # the period already runs from the 1st to `date`, as it would exactly duplicate it.
    if frequency == DigestFrequency.WEEKLY:
        span = _range(start, day)
        period_label = f"Week ({span})"
        heading = f"Weekly usage for {span}, {day.year} (UTC)"
        subject = f"DocumentAI weekly digest - {span}, {day.year}"
        tenant_when = span
        no_activity = f"No documents were processed {span}."
    elif frequency == DigestFrequency.MONTHLY:
        period_label = f"{day:%B %Y}"
        heading = f"Monthly usage for {day:%B %Y} (UTC)"
        subject = f"DocumentAI monthly digest - {day:%B %Y}"
        tenant_when = f"{day:%B %Y}"
        no_activity = f"No documents were processed in {day:%B %Y}."
    else:
        date_long = f"{day:%A}, {day:%B} {day.day}, {day.year}"
        period_label = f"{day:%b} {day.day}"
        # The report is built on UTC days - make that explicit in the heading.
        heading = f"Daily usage for {date_long} (UTC)"
        subject = f"DocumentAI daily digest - {day:%b} {day.day}, {day.year}"
        tenant_when = f"{day:%B} {day.day}"
        no_activity = f"No documents were processed on {day:%B} {day.day}."

    summary = [_row(period_label, p.total_records, p.total_pages_received, p.total_estimated_cost)]
    period_is_month_to_date = (start.year, start.month, start.day) == (day.year, day.month, 1)
    if not period_is_month_to_date:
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
    # "Top N tenants" only when the list is cut off; otherwise just "Tenant usage".
    usage_url = f"{config.app_base_url.rstrip('/')}/#usage"
    tenant_label = f"Top {len(top)} tenants" if more_tenants else "Tenant usage"
    tenant_heading = f"{tenant_label} ({tenant_when})"
    html_body = _render_template(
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


def send_usage_digest_email(recipients: list[str], data: DigestData) -> list[str]:
    """Render and send one usage digest. Returns addresses that failed."""
    config = get_env_config()
    if not config.ses_sender:
        raise ValueError("ses_sender must be configured")
    sender = formataddr((SENDER_DISPLAY_NAME, config.ses_sender))
    subject, html_body, text_body = _render(data)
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
