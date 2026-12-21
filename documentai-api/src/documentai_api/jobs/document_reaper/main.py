"""Document reaper job.

Finds DocumentRecord rows stuck in PROCESSING for more than one hour,
checks BDA for the actual job status, and resolves them to a terminal state.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from botocore.exceptions import ClientError

from documentai_api.constants.defaults import TTLDefaults
from documentai_api.constants.processing import (
    BdaJobStatus,
    ProcessStatus,
)
from documentai_api.logging import get_logger
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.utils.batch_operations import increment_resolved_count
from documentai_api.utils.bda import get_bda_job_status
from documentai_api.utils.cloudwatch import emit_reaper_stale_records_metric
from documentai_api.utils.ddb import query_stale_documents, stamp_reaped_status

logger = get_logger(__name__)


def _find_stale_records() -> list[dict[str, Any]]:
    """Query all non-terminal statuses for records older than the threshold."""
    created_before = datetime.now(UTC) - timedelta(
        hours=TTLDefaults.PROCESSING_REAPER_STALE_THRESHOLD_HOURS
    )
    return query_stale_documents(created_before)


def _mark_and_increment(
    file_name: str,
    batch_id: str | None,
    status: ProcessStatus,
    reason: str | None = None,
) -> str | None:
    """Mark a record terminal and increment the batch counter if it belongs to a batch."""
    applied = _mark_terminal(file_name, status, reason)

    if applied and batch_id:
        increment_resolved_count(batch_id)

    return status if applied else None


def _process_stale_record(ddb_record: dict[str, Any]) -> str | None:
    """Determine and apply the terminal status for a stale record.

    Returns the status that was applied, or None if the record was left alone.
    """
    file_name = ddb_record[DocumentMetadata.FILE_NAME]
    bda_invocation_arn = ddb_record.get(DocumentMetadata.BDA_INVOCATION_ARN)
    batch_id: str | None = ddb_record.get(DocumentMetadata.BATCH_ID)

    if not bda_invocation_arn:
        return _mark_and_increment(file_name, batch_id, ProcessStatus.TIMED_OUT)

    bda_status = get_bda_job_status(bda_invocation_arn)

    if bda_status is None:
        return _mark_and_increment(file_name, batch_id, ProcessStatus.TIMED_OUT)

    if BdaJobStatus.is_completed(bda_status):
        return _mark_and_increment(
            file_name,
            batch_id,
            ProcessStatus.FAILED,
            "BDA completed but result was never processed",
        )

    if BdaJobStatus.is_failed(bda_status):
        return _mark_and_increment(
            file_name,
            batch_id,
            ProcessStatus.FAILED,
            f"BDA reported status: {bda_status}",
        )

    # BDA job is still running or in an unrecognized state - leave it be
    return None


def _mark_terminal(file_name: str, status: ProcessStatus, reason: str | None = None) -> bool:
    """Write terminal status. Returns False if the pipeline already completed the record."""
    try:
        stamp_reaped_status(file_name, status, reason)
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            logger.info(f"Skipping {file_name!r} - pipeline already completed it")
            return False
        raise


def main() -> dict[str, Any]:
    stale = _find_stale_records()
    logger.info(f"Found {len(stale)} stale PROCESSING record(s)")
    emit_reaper_stale_records_metric(len(stale))

    counts: dict[str, int] = {}

    for ddb_record in stale:
        file_name = ddb_record[DocumentMetadata.FILE_NAME]

        try:
            reaped_status = _process_stale_record(ddb_record)

            if reaped_status:
                counts[reaped_status] = counts.get(reaped_status, 0) + 1
                logger.info(f"Resolved {file_name!r} -> {reaped_status}")
            else:
                logger.debug(f"Skipped {file_name!r} - BDA still in progress")
        except Exception as e:
            logger.error(f"Failed to reap {file_name!r}: {e}")
            counts["error"] = counts.get("error", 0) + 1

    return {"staleRecordsFound": len(stale), "outcomes": counts}
