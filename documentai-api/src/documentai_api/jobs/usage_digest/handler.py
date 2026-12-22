"""Lambda handler for the daily usage digest."""

from typing import Any

from documentai_api.constants.email import DigestFrequency
from documentai_api.jobs.usage_digest.main import is_recipient, main
from documentai_api.logging import get_logger, init
from documentai_api.utils.lambda_error_handler import handle_lambda_errors

logger = get_logger(__name__)


@handle_lambda_errors
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Lambda handler triggered hourly by EventBridge, or invoked manually.

    Event fields:
    - force: optional, true or "true" to send now, ignoring the send time and the sent-marker.
    - date: optional YYYY-MM-DD, a completed UTC day to send instead of yesterday; implies force.
    - to: optional address for a test send: only it gets the digest, now, ignoring the send
      time, the recipient list and the sent markers. Must already be a notification recipient,
      so an invoker can't send usage data to an arbitrary address.
    - frequency: optional daily, weekly or monthly, which digest a test send builds; needs `to`.

    The hourly schedule sends no fields, so it respects the send time.
    """
    event = event or {}
    force = str(event.get("force", "")).lower() == "true"
    date = str(event["date"]) if event.get("date") else None
    to = str(event["to"]).strip().lower() if event.get("to") else None
    frequency = DigestFrequency(event["frequency"]) if event.get("frequency") else None
    if frequency is not None and to is None:
        raise ValueError("frequency is a test send; also pass to")
    if to is not None and not is_recipient(to):
        raise ValueError("to must be an existing notification recipient")

    with init(__package__):
        result = main(force=force, date=date, frequency=frequency, to=to)
        logger.info(f"Usage digest complete: {result}")

    return result
