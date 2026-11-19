"""Lambda handler for Textract form result processing (SNS trigger)."""

from __future__ import annotations

import json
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


def _parse_sns_event(event: dict[str, Any]) -> tuple[str, str] | None:
    """Extract (textract_job_id, ddb_key) from an SNS-wrapped Textract notification.

    JobTag carries the document UUID (system jobId), used to look up the DDB
    record via the jobId GSI. Returns None if Status != SUCCEEDED.
    """
    try:
        message = json.loads(event["Records"][0]["Sns"]["Message"])
    except (KeyError, json.JSONDecodeError) as e:
        logger.error(f"Failed to parse SNS message: {e}")
        return None

    status = message.get("Status")
    if status != "SUCCEEDED":
        logger.info(f"Ignoring Textract job with status {status!r}")
        return None

    textract_job_id: str | None = message.get("JobId")
    doc_uuid: str | None = message.get("JobTag")

    if not textract_job_id or not doc_uuid:
        logger.error(f"Missing JobId or JobTag in Textract notification: {message}")
        return None

    record = get_ddb_by_job_id(doc_uuid)
    if not record:
        logger.error(f"No DDB record found for document UUID: {doc_uuid}")
        return None

    ddb_key: str | None = record.get(DocumentMetadata.FILE_NAME)
    if not ddb_key:
        logger.error(f"DDB record for UUID {doc_uuid} has no fileName")
        return None

    return textract_job_id, ddb_key


@handle_lambda_errors
def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    result_processor_started_at = datetime.now(UTC).isoformat()

    with init(__package__):
        parsed = _parse_sns_event(event)
        if parsed is None:
            return {"statusCode": 200}

        job_id, ddb_key = parsed
        logger.info(f"Processing Textract form completion: job={job_id} ddb_key={ddb_key}")

        try:
            main(
                job_id=job_id,
                ddb_key=ddb_key,
                result_processor_started_at=result_processor_started_at,
            )
        except Exception as e:
            logger.error(f"Form result processing failed for job {job_id}: {e}")
            try:
                record = get_ddb_record(ddb_key)
                batch_id = record.get(DocumentMetadata.BATCH_ID) if record else None
                classify_as_failed(
                    object_key=ddb_key,
                    error_message=str(e),
                    data=ClassificationData(
                        additional_info="Unhandled error in form result processor"
                    ),
                    result_processor_started_at=result_processor_started_at,
                    batch_id=batch_id,
                )
            except Exception as ddb_err:
                logger.error(f"Failed to mark document as failed in DDB: {ddb_err}")
            raise

    return {"statusCode": 200}
