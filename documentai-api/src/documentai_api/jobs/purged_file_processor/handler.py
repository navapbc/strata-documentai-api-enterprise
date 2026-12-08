"""Lambda handler for the purged file processor.

Triggered by EventBridge rules on S3 Object Deleted (Lifecycle Expiration)
events for the input and output buckets.
"""

from typing import Any

from documentai_api.jobs.purged_file_processor.main import main
from documentai_api.logging import get_logger, init
from documentai_api.utils.lambda_error_handler import handle_lambda_errors
from documentai_api.utils.s3 import extract_s3_info_from_event

logger = get_logger(__name__)


@handle_lambda_errors
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Lambda handler triggered by S3 lifecycle expiration via EventBridge.

    Stamps s3InputPurgedAt or s3OutputPurgedAt on the DynamoDB record
    depending on which bucket the deletion event came from.
    """
    key, bucket, *_ = extract_s3_info_from_event(event)
    event_time: str = event["time"]

    with init(__package__):
        main(object_key=key, bucket_name=bucket, event_time=event_time)

    return {"statusCode": 200}
