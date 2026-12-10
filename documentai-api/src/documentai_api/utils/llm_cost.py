import importlib.resources
import json
from functools import lru_cache

from documentai_api.constants.processing import (
    ServiceCostService,
    ServiceCostSubReason,
    TextractOperation,
)
from documentai_api.dtos.service_cost import ServiceCostKey


@lru_cache(maxsize=1)
def _load_model_cost() -> dict[str, dict[str, float]]:
    data = (
        importlib.resources.files("documentai_api.config").joinpath("model_cost.json").read_text()
    )
    result: dict[str, dict[str, float]] = json.loads(data)
    return result


def compute_llm_cost(model_id: str, input_tokens: int, output_tokens: int) -> float | None:
    """Return the total cost in USD for a single model invocation, or None if the model is unpriced."""
    pricing = _load_model_cost().get(model_id)
    if not pricing:
        return None
    return float(
        (input_tokens * pricing["input_per_1m"] + output_tokens * pricing["output_per_1m"])
        / 1_000_000
    )


def compute_llm_input_cost(model_id: str, input_tokens: int) -> float | None:
    """Return the input token cost in USD, or None if the model is unpriced."""
    pricing = _load_model_cost().get(model_id)
    if not pricing:
        return None
    return float(input_tokens * pricing["input_per_1m"] / 1_000_000)


def compute_llm_output_cost(model_id: str, output_tokens: int) -> float | None:
    """Return the output token cost in USD, or None if the model is unpriced."""
    pricing = _load_model_cost().get(model_id)
    if not pricing:
        return None
    return float(output_tokens * pricing["output_per_1m"] / 1_000_000)


def compute_textract_cost(
    pages: int, operation: TextractOperation = TextractOperation.ANALYZE_ID
) -> float:
    """Return the cost in USD for a Textract operation on the given number of pages."""
    pricing = _load_model_cost()["textract"]
    return float(pages * pricing[f"{operation}_per_page"])


def compute_bda_cost(pages: int, is_custom: bool) -> float:
    """Return the cost in USD for BDA on the given number of pages."""
    pricing = _load_model_cost()["bda"]
    rate = pricing["custom_output_per_page"] if is_custom else pricing["standard_output_per_page"]
    return float(pages * rate)


TEXTRACT_OPERATION_BY_SUB_REASON = {
    ServiceCostSubReason.ANALYZE_ID: TextractOperation.ANALYZE_ID,
    ServiceCostSubReason.ANALYZE_DOCUMENT_LAYOUT: TextractOperation.ANALYZE_DOCUMENT_LAYOUT,
    ServiceCostSubReason.ANALYZE_DOCUMENT_FORMS: TextractOperation.ANALYZE_DOCUMENT_FORMS,
    ServiceCostSubReason.ANALYZE_DOCUMENT_TABLES: TextractOperation.ANALYZE_DOCUMENT_TABLES,
    ServiceCostSubReason.DETECT_DOCUMENT_TEXT: TextractOperation.DETECT_DOCUMENT_TEXT,
}


def compute_service_cost(key: ServiceCostKey, pages: int) -> float:
    """Return the cost in USD for a per-page service entry, priced from its key.

    Raises ValueError if the key's service and sub_reason don't form a billable operation,
    so a cost can't be recorded under a mismatched key.
    """
    if key.service == ServiceCostService.BDA:
        if key.operation == ServiceCostSubReason.BDA_CUSTOM_OUTPUT:
            return compute_bda_cost(pages, is_custom=True)
        if key.operation == ServiceCostSubReason.BDA_STANDARD_OUTPUT:
            return compute_bda_cost(pages, is_custom=False)
    elif key.service == ServiceCostService.TEXTRACT:
        operation = TEXTRACT_OPERATION_BY_SUB_REASON.get(key.operation)
        if operation is not None:
            return compute_textract_cost(pages, operation)
    raise ValueError(f"No pricing for service cost key: {key}")
