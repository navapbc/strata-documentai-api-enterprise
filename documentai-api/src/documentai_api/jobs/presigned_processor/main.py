"""Presigned upload processor: convert if needed and move to input for processing."""

from documentai_api.classifiers.document_classification import classify_as_failed
from documentai_api.constants.processing import ProcessStatus
from documentai_api.dtos.classification import ClassificationData
from documentai_api.logging import get_logger
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.utils.ddb import get_ddb_record
from documentai_api.utils.uploads import ImageConversionError, move_presigned_to_input

logger = get_logger(__name__)


def main(object_key: str, bucket_name: str) -> None:
    """Convert a presigned upload if needed and write it to the input bucket.

    The file already lives in preprocessing under {prefix}/{tenant_id}/presigned/{filename}.
    After conversion (or pass-through for native types), it is written to input at
    {input_prefix}/{tenant_id}/{filename}, which triggers the normal document processor.
    """
    filename = object_key.split("/")[-1]

    ddb_record = get_ddb_record(filename) if filename else None
    if not ddb_record:
        raise ValueError(f"No DynamoDB record found for presigned upload: {filename}")

    tenant_id = ddb_record[DocumentMetadata.TENANT_ID]
    if not tenant_id:
        raise ValueError(f"DynamoDB record for {filename} has no tenantId")

    status = ddb_record.get(DocumentMetadata.PROCESS_STATUS, "")
    if not ProcessStatus.is_awaiting_processing(status):
        logger.warning(f"Skipping duplicate presigned event for {filename}: status is {status!r}")
        return

    try:
        content_type, input_uri = move_presigned_to_input(
            src_bucket=bucket_name,
            src_key=object_key,
            tenant_id=tenant_id,
        )
    except ImageConversionError as e:
        logger.exception(f"Conversion failed for {filename}")
        classify_as_failed(
            object_key=filename,
            error_message="Format conversion failed",
            data=ClassificationData(additional_info=str(e)),
        )
        return
    except Exception as e:
        # Mark the document failed rather than re-raising: an exception here would only trigger
        # Lambda's async retry and then be dropped (the worker module configures no on-failure
        # destination), leaving the record stuck in pending_upload. The client needs a terminal
        # status; a failed upload can be re-submitted.
        logger.exception(f"Unexpected error processing presigned upload {filename}")
        classify_as_failed(
            object_key=filename,
            error_message="Presigned upload processing failed",
            data=ClassificationData(additional_info=str(e)),
        )
        return

    logger.info(
        f"Presigned upload processed: {filename}",
        extra={"input_uri": input_uri, "content_type": content_type},
    )
