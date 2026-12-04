"""Lambda handler for Textract form result processing (SNS trigger)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from documentai_api.classifiers.document_classification import classify_as_failed
from documentai_api.dtos.classification import ClassificationData
from documentai_api.jobs.form_result_processor.main import main
from documentai_api.logging import get_logger, init
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.telemetry import setup as setup_otel
from documentai_api.utils.ddb import get_ddb_by_job_id, get_ddb_record
from documentai_api.utils.lambda_error_handler import handle_lambda_errors

logger = get_logger(__name__)

setup_otel()


_SUCCEEDED = "SUCCEEDED"


@dataclass(frozen=True)
class _TextractNotification:
    status: str
    textract_job_id: str
    ddb_key: str
    status_message: str | None = None


def _parse_sns_event(event: dict[str, Any]) -> _TextractNotification | None:
    """Extract the Textract job and its document from an SNS-wrapped notification.

    JobTag carries the document UUID (system jobId), used to look up the DDB
    record via the jobId GSI. Returns None if the message can't be tied to a document.
    The status is returned as sent: the caller decides what to do with a failed job.
    """
    try:
        message = json.loads(event["Records"][0]["Sns"]["Message"])
    except (KeyError, json.JSONDecodeError) as e:
        logger.error(f"Failed to parse SNS message: {e}")
        return None

    status: str | None = message.get("Status")
    textract_job_id: str | None = message.get("JobId")
    doc_uuid: str | None = message.get("JobTag")

    if not status or not textract_job_id or not doc_uuid:
        logger.error(f"Missing Status, JobId or JobTag in Textract notification: {message}")
        return None

    record = get_ddb_by_job_id(doc_uuid)
    if not record:
        logger.error(f"No DDB record found for document UUID: {doc_uuid}")
        return None

    ddb_key: str | None = record.get(DocumentMetadata.FILE_NAME)
    if not ddb_key:
        logger.error(f"DDB record for UUID {doc_uuid} has no fileName")
        return None

    return _TextractNotification(
        status=status,
        textract_job_id=textract_job_id,
        ddb_key=ddb_key,
        status_message=message.get("StatusMessage"),
    )


def _mark_failed(
    ddb_key: str, error_message: str, additional_info: str, result_processor_started_at: str
) -> None:
    """Mark the document failed. Never raises: a DDB error here must not mask the original one."""
    try:
        record = get_ddb_record(ddb_key)
        batch_id = record.get(DocumentMetadata.BATCH_ID) if record else None
        classify_as_failed(
            object_key=ddb_key,
            error_message=error_message,
            data=ClassificationData(additional_info=additional_info),
            result_processor_started_at=result_processor_started_at,
            batch_id=batch_id,
        )
    except Exception as ddb_err:
        logger.error(f"Failed to mark document as failed in DDB: {ddb_err}")


@handle_lambda_errors
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    result_processor_started_at = datetime.now(UTC).isoformat()

    with init(__package__):
        notification = _parse_sns_event(event)
        if notification is None:
            return {"statusCode": 200}

        job_id, ddb_key = notification.textract_job_id, notification.ddb_key

        if notification.status != _SUCCEEDED:
            # Textract gave up; retrying this notification can't help, so don't raise.
            logger.error(
                f"Textract job {job_id} ended with status {notification.status!r} for {ddb_key}: "
                f"{notification.status_message}"
            )
            _mark_failed(
                ddb_key,
                f"Textract job {notification.status}: {notification.status_message or 'no message'}",
                "Textract form analysis did not complete",
                result_processor_started_at,
            )
            return {"statusCode": 200}

        logger.info(f"Processing Textract form completion: job={job_id} ddb_key={ddb_key}")

        try:
            main(
                job_id=job_id,
                ddb_key=ddb_key,
                result_processor_started_at=result_processor_started_at,
            )
        except Exception as e:
            logger.error(f"Form result processing failed for job {job_id}: {e}")
            _mark_failed(
                ddb_key,
                str(e),
                "Unhandled error in form result processor",
                result_processor_started_at,
            )
            raise

    return {"statusCode": 200}
