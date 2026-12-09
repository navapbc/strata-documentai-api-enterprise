import importlib.resources
import json
from functools import lru_cache

from documentai_api.constants.processing import TextractOperation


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
