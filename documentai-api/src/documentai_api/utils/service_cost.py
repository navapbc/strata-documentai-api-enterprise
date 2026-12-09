"""Record BDA and Textract page costs on the document's estimatedCost map."""

from documentai_api.constants.processing import (
    PipelineStep,
    ServiceCostService,
    ServiceCostSubReason,
    TextractOperation,
)
from documentai_api.dtos.service_cost import ServiceCostKey
from documentai_api.logging import get_logger
from documentai_api.utils.ddb import write_service_cost
from documentai_api.utils.llm_cost import TEXTRACT_OPERATION_BY_SUB_REASON

logger = get_logger(__name__)

_SUB_REASON_BY_TEXTRACT_OPERATION = {v: k for k, v in TEXTRACT_OPERATION_BY_SUB_REASON.items()}


def track_textract_cost(
    ddb_key: str | None,
    pipeline_step: PipelineStep,
    operation: TextractOperation,
    pages: int = 1,
) -> None:
    """Record the cost of a Textract call. A failed write only logs."""
    if not ddb_key:
        return
    try:
        key = ServiceCostKey(
            ServiceCostService.TEXTRACT, pipeline_step, _SUB_REASON_BY_TEXTRACT_OPERATION[operation]
        )
        write_service_cost(ddb_key, key, pages)
    except Exception as e:
        logger.warning(f"Failed to record Textract cost for {ddb_key}: {e}")


def track_bda_cost(ddb_key: str | None, pages: int, is_custom: bool) -> None:
    """Record the cost of a BDA invocation. A failed write only logs."""
    if not ddb_key or pages <= 0:
        return
    try:
        sub_reason = (
            ServiceCostSubReason.BDA_CUSTOM_OUTPUT
            if is_custom
            else ServiceCostSubReason.BDA_STANDARD_OUTPUT
        )
        key = ServiceCostKey(ServiceCostService.BDA, PipelineStep.EXTRACTION, sub_reason)
        write_service_cost(ddb_key, key, pages)
    except Exception as e:
        logger.warning(f"Failed to record BDA cost for {ddb_key}: {e}")
