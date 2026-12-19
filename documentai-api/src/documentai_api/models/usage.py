"""Response models for usage reporting."""

from pydantic import Field

from documentai_api.constants.metrics import MetricsGranularity
from documentai_api.models.base import BaseApiResponse

# These fields mirror UsageStats (dtos/usage_stats.py) intentionally.
# UsageStats owns the snake_case S3 contract (job <-> API); these models own
# the camelCase API response contract (API <-> FE). They are tested to stay
# in sync (tests/dtos/test_usage_stats.py::test_usage_stats_fields_match_response_models).


class ModelUsage(BaseApiResponse):
    """Tokens and estimated cost for one model."""

    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost: float = 0.0


class TenantUsage(BaseApiResponse):
    """Tenant usage row.

    When the `X-Hide-Sensitive-Data: true` header is sent, `masked_tenant_id` is populated. The real
    `tenant_id` is always returned so that frontend filter calls continue to
    work - `masked_tenant_id` is for display only.
    """

    tenant_id: str = ""
    masked_tenant_id: str | None = None
    total_records: int = 0
    total_bda_invocations: int = 0
    total_file_size_bytes: int = 0
    total_bda_pages: int = 0
    total_pages_received: int = 0
    total_bedrock_input_tokens: int = 0
    total_bedrock_output_tokens: int = 0
    total_estimated_cost: float = 0.0
    by_model: dict[str, ModelUsage] = Field(default_factory=dict)


class DailyUsage(BaseApiResponse):
    date: str = ""
    total_records: int = 0
    total_bda_invocations: int = 0
    total_bda_pages: int = 0
    total_pages_received: int = 0
    total_file_size_bytes: int = 0
    total_bedrock_input_tokens: int = 0
    total_bedrock_output_tokens: int = 0
    total_estimated_cost: float = 0.0
    by_model: dict[str, ModelUsage] = Field(default_factory=dict)
    partial: bool = False


class MonthTotals(BaseApiResponse):
    """Aggregated usage totals for a single month."""

    month: str
    total_records: int = 0
    total_bda_invocations: int = 0
    total_file_size_bytes: int = 0
    total_bda_pages: int = 0
    total_pages_received: int = 0
    total_bedrock_input_tokens: int = 0
    total_bedrock_output_tokens: int = 0
    total_estimated_cost: float = 0.0


class YtdUsageResponse(BaseApiResponse):
    year: int
    granularity: str = MetricsGranularity.YTD
    months: list[MonthTotals] = Field(default_factory=list)


class MonthlyUsageResponse(BaseApiResponse):
    month: str
    granularity: str = MetricsGranularity.MONTHLY
    tenants: list[TenantUsage] = Field(default_factory=list)


class DailyUsageResponse(BaseApiResponse):
    month: str
    granularity: str = MetricsGranularity.DAILY
    days: list[DailyUsage] = Field(default_factory=list)
