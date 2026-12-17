"""Lambda handler for the daily usage digest."""

from typing import Any

from documentai_api.jobs.usage_digest.main import main
from documentai_api.logging import get_logger, init
from documentai_api.utils.lambda_error_handler import handle_lambda_errors

logger = get_logger(__name__)


@handle_lambda_errors
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Lambda handler triggered hourly by EventBridge, or invoked manually.

    Event fields:
    - force: optional, true or "true" to send now, ignoring the send time and the sent-marker.
    - date: optional YYYY-MM-DD, a completed UTC day to send instead of yesterday; implies force.

    The hourly schedule sends no fields, so it respects the send time.
    """
    event = event or {}
    force = str(event.get("force", "")).lower() == "true"
    date = str(event["date"]) if event.get("date") else None

    with init(__package__):
        result = main(force=force, date=date)
        logger.info(f"Usage digest complete: {result}")

    return result
