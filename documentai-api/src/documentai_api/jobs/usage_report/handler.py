"""Lambda handler for monthly tenant usage report generation."""

from typing import Any

from documentai_api.jobs.usage_report.main import main, resolve_month
from documentai_api.logging import get_logger, init
from documentai_api.utils.lambda_error_handler import handle_lambda_errors

logger = get_logger(__name__)


@handle_lambda_errors
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Lambda handler triggered by EventBridge schedule or manual invocation.

    Event fields:
    - month: Target month (YYYY-MM), "current", or "previous". Required.
    """
    yyyymm = event.get("month")
    if not yyyymm:
        raise ValueError("'month' (YYYY-MM, 'current', or 'previous') is required")

    yyyymm = resolve_month(yyyymm)

    with init(__package__):
        logger.info(f"Generating usage report for {yyyymm}")
        result = main(yyyymm)
        logger.info(f"Usage report complete: {result}")

    return result
