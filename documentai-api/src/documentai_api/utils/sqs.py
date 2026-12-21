"""SQS utilities."""

import json
from typing import Any

from opentelemetry.propagate import inject

from documentai_api.config.env import get_env_config
from documentai_api.dtos.processing import OcrMappingMessage
from documentai_api.logging import get_logger
from documentai_api.services import sqs as sqs_service

logger = get_logger(__name__)


def enqueue_ocr_mapping_message(
    ddb_key: str,
    document_type: str,
    ocr_blocks_uri: str,
    tenant_id: str,
    batch_id: str | None,
) -> bool:
    """Enqueue an OCR mapping extraction request.

    Resolves the queue URL from config. Returns False and logs a warning if the
    queue URL is not configured; raises on send failure.
    """
    queue_url = get_env_config().ocr_mapping_queue_url
    if not queue_url:
        logger.warning("OCR_MAPPING_QUEUE_URL not set, skipping OCR mapping extraction")
        return False

    carrier: dict[str, str] = {}
    inject(carrier)
    message_attributes: dict[str, Any] | None = {
        k: {"DataType": "String", "StringValue": v} for k, v in carrier.items()
    } or None
    payload = json.dumps(
        OcrMappingMessage(
            ddb_key=ddb_key,
            document_type=document_type,
            ocr_blocks_uri=ocr_blocks_uri,
            tenant_id=tenant_id,
            batch_id=batch_id,
        ).to_dict()
    )
    sqs_service.send_message(queue_url, payload, message_attributes)
    return True
