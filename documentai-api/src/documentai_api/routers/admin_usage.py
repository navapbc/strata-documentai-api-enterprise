"""Admin usage reporting endpoint."""

import asyncio
import json
from calendar import monthrange
from datetime import UTC, datetime
from typing import Any

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, Response, status

from documentai_api.annotations import AdminClaims, IsHideSensitiveData, OutputFormat
from documentai_api.config.env import get_env_config
from documentai_api.constants.api import ApiVisualizationTag
from documentai_api.constants.metrics import (
    METRICS_USAGE_REPORT_DAILY_S3_PREFIX,
    METRICS_USAGE_REPORT_S3_PREFIX,
    USAGE_FIRST_REPORT_YEAR,
    MetricsGranularity,
)
from documentai_api.constants.processing import OutputFormatType
from documentai_api.dtos.usage_stats import UsageStats
from documentai_api.logging import get_logger
from documentai_api.models.usage import (
    DailyUsage,
    DailyUsageResponse,
    MonthlyUsageResponse,
    MonthTotals,
    TenantUsage,
    YtdUsageResponse,
)
from documentai_api.services import s3 as s3_service
from documentai_api.utils.auth import verify_jwt_with_role
from documentai_api.utils.jwt_auth import tenant_scope
from documentai_api.utils.response_builder import build_csv_response
from documentai_api.utils.sensitive_data_mask import mask_tenant

logger = get_logger(__name__)

router = APIRouter(
    prefix="/v1/admin/usage",
    tags=[ApiVisualizationTag.ADMIN_USAGE],
    dependencies=[Depends(verify_jwt_with_role)],
)


def _read_monthly_report(bucket: str, month: str) -> list[dict[str, Any]]:
    """Read the pre-computed monthly usage report from S3."""
    s3_key = f"{METRICS_USAGE_REPORT_S3_PREFIX}={month}/report.json"
    try:
        obj = s3_service.get_object(bucket, s3_key)
        report: dict[str, Any] = json.loads(obj["Body"].read().decode())
        tenants: list[dict[str, Any]] = report.get("tenants", [])
        return tenants
    except ClientError as e:
        if e.response["Error"]["Code"] == "NoSuchKey":
            return []
        raise
    except (json.JSONDecodeError, KeyError) as e:
        logger.warning(f"Skipping corrupt monthly report for {s3_key}: {e}")
        return []


async def _read_daily_usage(bucket: str, month: str, tenant_id: str | None) -> list[dict[str, Any]]:
    """Read daily usage stats for a month.

    Prior days: reads deduped files from usage-report/utc/date= (written by usage_report job).
    Current day: falls back to the metrics aggregator's near-real-time stats,
    tagged with partial=true so the FE can indicate the data is not yet finalized.
    """
    from documentai_api.utils.metrics import _get_daily_metrics

    year, mo = int(month[:4]), int(month[5:7])
    days_in_month = monthrange(year, mo)[1]
    today = datetime.now(UTC).strftime("%Y-%m-%d")

    async def fetch_day(day: int) -> dict[str, Any] | None:
        date_str = f"{month}-{day:02d}"

        # Current day always comes from the metrics aggregator (near-real-time)
        if date_str == today:
            metrics = await asyncio.to_thread(
                _get_daily_metrics, bucket, date_str, date_str, tenant_id
            )
            daily_stats = metrics.get("daily_stats", [])
            if daily_stats:
                stats = UsageStats.from_aggregator(daily_stats[0])
                return {"date": date_str, **stats.to_dict(), "partial": True}
            return None

        # Prior days: read deduped usage-report file
        if tenant_id:
            s3_key = (
                f"{METRICS_USAGE_REPORT_DAILY_S3_PREFIX}={date_str}/tenant={tenant_id}/stats.json"
            )
        else:
            s3_key = f"{METRICS_USAGE_REPORT_DAILY_S3_PREFIX}={date_str}/stats.json"

        try:
            obj = await asyncio.to_thread(s3_service.get_object, bucket, s3_key)
            raw = json.loads(obj["Body"].read().decode())
            stats = UsageStats.from_dict(raw)
            return {"date": date_str, **stats.to_dict()}
        except ClientError as e:
            if e.response["Error"]["Code"] != "NoSuchKey":
                raise
        except (json.JSONDecodeError, KeyError) as e:
            logger.warning(f"Skipping corrupt stats for {s3_key}: {e}")

        return None

    results = await asyncio.gather(*[fetch_day(day) for day in range(1, days_in_month + 1)])
    return [r for r in results if r is not None]


async def _merge_current_month_live(
    bucket: str, month: str, tenants_raw: list[dict[str, Any]], effective_tenant: str | None
) -> None:
    """Merge today's live aggregator numbers into tenants_raw in-place.

    Only called when month == current UTC month. Mutates tenants_raw.
    """
    from documentai_api.schemas.tenants import TenantRecord
    from documentai_api.utils.metrics import _get_daily_metrics
    from documentai_api.utils.tenants import list_tenants

    today = datetime.now(UTC).strftime("%Y-%m-%d")

    if effective_tenant:
        tenant_ids = [effective_tenant]
    else:
        report_tids = {t["tenant_id"] for t in tenants_raw}
        try:
            active = await asyncio.to_thread(list_tenants, active_only=False)
            tenant_ids = list(report_tids | {t[TenantRecord.TENANT_ID] for t in active})
        except Exception:
            logger.warning("tenant registry unavailable; falling back to report tenants only")
            tenant_ids = list(report_tids)

    today_results = await asyncio.gather(
        *[asyncio.to_thread(_get_daily_metrics, bucket, today, today, tid) for tid in tenant_ids]
    )

    for tid, today_metrics in zip(tenant_ids, today_results, strict=True):
        today_stats = today_metrics.get("daily_stats", [])
        if not today_stats:
            continue
        additions = UsageStats.from_aggregator(today_stats[0])
        matched = next((t for t in tenants_raw if t.get("tenant_id") == tid), None)
        if matched:
            merged = UsageStats.sum([UsageStats.from_dict(matched), additions])
            matched.update(merged.to_dict())
        else:
            tenants_raw.append({"tenant_id": tid, **additions.to_dict()})


async def _get_ytd_usage(bucket: str, year: int, tenant_id: str | None) -> YtdUsageResponse:
    """Aggregate monthly usage reports Jan through current month for a given year."""
    now = datetime.now(UTC)
    last_month = now.month if now.year == year else 12
    current_month = now.strftime("%Y-%m")
    months = [f"{year}-{m:02d}" for m in range(1, last_month + 1)]

    reports: list[list[dict[str, Any]]] = list(
        await asyncio.gather(*[asyncio.to_thread(_read_monthly_report, bucket, m) for m in months])
    )

    for i, month in enumerate(months):
        if month == current_month:
            await _merge_current_month_live(bucket, month, reports[i], tenant_id)
            break

    month_totals = []
    for month, tenants_raw in zip(months, reports, strict=True):
        if tenant_id:
            tenants_raw = [t for t in tenants_raw if t.get("tenant_id") == tenant_id]
        totals = UsageStats()
        for t in tenants_raw:
            totals = UsageStats.sum([totals, UsageStats.from_dict(t)])
        d = totals.to_dict()
        d.pop("by_model", None)
        month_totals.append(MonthTotals(month=month, **d))

    return YtdUsageResponse(year=year, months=month_totals)


@router.get("", response_model=None)
async def get_usage(
    claims: AdminClaims,
    is_hide_sensitive_data: IsHideSensitiveData,
    month: str | None = None,
    year: int | None = None,
    tenant_id: str | None = None,
    granularity: MetricsGranularity = MetricsGranularity.MONTHLY,
    output_format: OutputFormat = OutputFormatType.JSON,
) -> MonthlyUsageResponse | DailyUsageResponse | YtdUsageResponse | Response:
    """Get usage report for a given month or year.

    granularity=monthly: per-tenant totals for the month.
    granularity=daily: per-day breakdown for a specific tenant or global.
    granularity=ytd: per-month totals for the year (Jan through current month).

    Super-admins see all tenants (or filter with ?tenant_id=X).
    Tenant-admins see only their own.
    Defaults to the current month/year if not specified.
    """
    aws_config = get_env_config()
    bucket = aws_config.ddb_export_bucket_name
    if not bucket:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Metrics bucket not configured",
        )

    scope = tenant_scope(claims)
    # Tenant-admins are locked to their own; super-admins can optionally filter.
    effective_tenant = scope or tenant_id

    if granularity == MetricsGranularity.YTD:
        target_year = year or datetime.now(UTC).year
        current_year = datetime.now(UTC).year
        if not (USAGE_FIRST_REPORT_YEAR <= target_year <= current_year):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"year must be between {USAGE_FIRST_REPORT_YEAR} and {current_year}",
            )
        ytd = await _get_ytd_usage(bucket, target_year, effective_tenant)
        if output_format == OutputFormatType.CSV:
            return build_csv_response([m.model_dump(by_alias=True) for m in ytd.months])
        return ytd

    if not month:
        month = datetime.now(UTC).strftime("%Y-%m")
    else:
        try:
            datetime.strptime(month, "%Y-%m")
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="month must be in YYYY-MM format",
            ) from None

    if granularity == MetricsGranularity.DAILY:
        # Prior days: deduped files from usage_report job.
        # Current day: near-real-time from metrics aggregator, tagged partial=true.
        data = await _read_daily_usage(bucket, month, effective_tenant)
        days = [DailyUsage(**d) for d in data]
        if output_format == OutputFormatType.CSV:
            return build_csv_response(
                [d.model_dump(by_alias=True, exclude={"by_model"}) for d in days]
            )
        return DailyUsageResponse(month=month, days=days)

    # Monthly
    tenants_raw = _read_monthly_report(bucket, month)

    current_month = datetime.now(UTC).strftime("%Y-%m")
    if month == current_month:
        await _merge_current_month_live(bucket, month, tenants_raw, effective_tenant)

    if effective_tenant:
        tenants_raw = [t for t in tenants_raw if t.get("tenant_id") == effective_tenant]

    tenants = [
        TenantUsage(
            **t,
            masked_tenant_id=mask_tenant(t["tenant_id"]).id
            if is_hide_sensitive_data and t.get("tenant_id")
            else None,
        )
        for t in tenants_raw
    ]

    if output_format == OutputFormatType.CSV:
        return build_csv_response(
            [t.model_dump(by_alias=True, exclude={"by_model"}) for t in tenants]
        )

    return MonthlyUsageResponse(month=month, tenants=tenants)
