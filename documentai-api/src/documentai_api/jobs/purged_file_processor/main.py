"""Purged file processor.

Stamps s3InputPurgedAt or s3OutputPurgedAt on the DynamoDB record when S3
removes a file via a lifecycle expiration rule.
"""

from documentai_api.config.env import get_env_config
from documentai_api.logging import get_logger
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.utils.ddb import stamp_s3_input_purged_at, stamp_s3_output_purged_at
from documentai_api.utils.s3 import parse_s3_uri

logger = get_logger(__name__)


def _input_bucket_name() -> str:
    bucket, _ = parse_s3_uri(get_env_config().input_location)
    return bucket


def _output_bucket_name() -> str:
    bucket, _ = parse_s3_uri(get_env_config().output_location)
    return bucket


def _file_name_from_input_key(object_key: str) -> str:
    """Extract fileName from an input key: input/{tenant}/{fileName}."""
    return object_key.split("/")[-1]


def _file_name_from_output_key(object_key: str) -> str:
    """Extract fileName from an output key: processed/{tenant}/{fileName}/...

    The fileName is always the third segment regardless of how many segments
    follow (method, result.json, etc.).
    """
    parts = object_key.split("/")
    # processed / {tenant} / {fileName} / ...
    if len(parts) < 3:
        raise ValueError(f"Unexpected output key structure: {object_key!r}")
    return parts[2]


def main(object_key: str, bucket_name: str, event_time: str) -> None:
    """Write s3InputPurgedAt or s3OutputPurgedAt to the DDB record.

    event_time should be the ISO-8601 timestamp from event["time"] so the
    recorded value reflects when S3 actually expired the object, not when
    this Lambda ran.
    """
    if bucket_name == _input_bucket_name():
        file_name = _file_name_from_input_key(object_key)
        existed = stamp_s3_input_purged_at(file_name, event_time)
        field = DocumentMetadata.S3_INPUT_PURGED_AT
    elif bucket_name == _output_bucket_name():
        file_name = _file_name_from_output_key(object_key)
        existed = stamp_s3_output_purged_at(file_name, event_time)
        field = DocumentMetadata.S3_OUTPUT_PURGED_AT
    else:
        logger.warning(
            f"Unexpected bucket {bucket_name!r} for purge event on {object_key!r}, skipping"
        )
        return

    if existed:
        logger.info(f"Recorded {field} for {file_name!r} (s3://{bucket_name}/{object_key})")
    else:
        logger.info(
            f"Skipping {file_name!r} - no record found (TTL may have expired before lifecycle purge, or key resolves to a non-document segment like a truncated copy)"
        )
