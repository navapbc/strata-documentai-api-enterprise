"""Usage metrics DTO - S3 contract between usage_report job and API."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from typing import Any

from documentai_api.dtos.llm_usage import LlmTokenKey

# Per-model usage entry keys inside UsageStats.by_model
MODEL_INPUT_TOKENS = "input_tokens"
MODEL_OUTPUT_TOKENS = "output_tokens"
MODEL_ESTIMATED_COST = "estimated_cost"

_COST_DECIMAL_PLACES = 10


def _empty_model_entry() -> dict[str, float]:
    return {MODEL_INPUT_TOKENS: 0, MODEL_OUTPUT_TOKENS: 0, MODEL_ESTIMATED_COST: 0.0}


def _to_float(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def merge_model_usage(
    target: dict[str, dict[str, float]], source: dict[str, dict[str, float]]
) -> None:
    for model_id, entry in source.items():
        merged = target.setdefault(model_id, _empty_model_entry())
        merged[MODEL_INPUT_TOKENS] = int(
            merged[MODEL_INPUT_TOKENS] + _to_float(entry.get(MODEL_INPUT_TOKENS))
        )
        merged[MODEL_OUTPUT_TOKENS] = int(
            merged[MODEL_OUTPUT_TOKENS] + _to_float(entry.get(MODEL_OUTPUT_TOKENS))
        )
        merged[MODEL_ESTIMATED_COST] = round(
            merged[MODEL_ESTIMATED_COST] + _to_float(entry.get(MODEL_ESTIMATED_COST)),
            _COST_DECIMAL_PLACES,
        )


def model_usage_from_maps(
    tokens_by_model: dict[str, Any] | None, estimated_cost: dict[str, Any] | None
) -> dict[str, dict[str, float]]:
    """Collapse a record's tokensByModel / estimatedCost maps into per-model totals.

    Both maps share the key format {model}#{reason}#{sub_reason}#{in|out}. Keys in any
    other shape (legacy nested maps, BDA/Textract "pages" cost entries) are skipped.
    """
    by_model: dict[str, dict[str, float]] = {}
    if not isinstance(tokens_by_model, dict):
        return by_model
    costs = estimated_cost if isinstance(estimated_cost, dict) else {}
    for raw_key, raw_tokens in tokens_by_model.items():
        key = LlmTokenKey.parse(raw_key)
        if key is None:
            continue
        entry = by_model.setdefault(key.model_id, _empty_model_entry())
        tokens = int(_to_float(raw_tokens))
        if key.is_input:
            entry[MODEL_INPUT_TOKENS] += tokens
        else:
            entry[MODEL_OUTPUT_TOKENS] += tokens
        entry[MODEL_ESTIMATED_COST] = round(
            entry[MODEL_ESTIMATED_COST] + _to_float(costs.get(raw_key)), _COST_DECIMAL_PLACES
        )
    return by_model


def sum_estimated_cost(estimated_cost: dict[str, Any] | None) -> float:
    """Sum every value in a record's estimatedCost map: LLM, BDA and Textract entries.

    Unlike model_usage_from_maps this does not look at key shapes, so any cost entry
    written to the map counts toward the document's total.
    """
    if not isinstance(estimated_cost, dict):
        return 0.0
    return round(sum(_to_float(v) for v in estimated_cost.values()), _COST_DECIMAL_PLACES)


def _clean_by_model(raw: Any) -> dict[str, dict[str, float]]:
    """Coerce a by_model dict from S3/Athena JSON into canonical numeric entries."""
    cleaned: dict[str, dict[str, float]] = {}
    if isinstance(raw, dict):
        merge_model_usage(cleaned, {m: e for m, e in raw.items() if isinstance(e, dict)})
    return cleaned


@dataclass
class UsageStats:
    """The usage metric fields shared across job writes and API reads.

    All fields default to 0 for backward compatibility - an old stats.json
    missing a newly added field reads as 0, not an error.

    total_bedrock_*_tokens are sums over by_model, which holds per-model
    {input_tokens, output_tokens, estimated_cost} for LLM calls only.
    total_estimated_cost is the sum of the whole estimatedCost map, so it also includes
    BDA and Textract page costs and can exceed the sum of by_model costs.

    Records processed before cost tracking (Dec 9, 2026 in dev) have a NULL
    estimatedCost map: their LLM cost is priced from the legacy token columns, but
    their BDA and Textract costs are missing, so those months under-report.
    Deliberately not backfilled.
    """

    total_records: int = 0
    total_bda_invocations: int = 0
    total_file_size_bytes: int = 0
    total_bda_pages: int = 0
    # pages in the documents as uploaded (pages_detected), before truncation;
    # the metrics aggregator stores this as usage_stats.total_pages
    total_pages_received: int = 0
    total_bedrock_input_tokens: int = 0
    total_bedrock_output_tokens: int = 0
    total_estimated_cost: float = 0.0
    by_model: dict[str, dict[str, float]] = field(default_factory=dict)

    @classmethod
    def sum(cls, items: Iterable[UsageStats]) -> UsageStats:
        """Sum multiple UsageStats into one."""
        total = cls()
        for item in items:
            total.total_records += item.total_records
            total.total_bda_invocations += item.total_bda_invocations
            total.total_file_size_bytes += item.total_file_size_bytes
            total.total_bda_pages += item.total_bda_pages
            total.total_pages_received += item.total_pages_received
            total.total_bedrock_input_tokens += item.total_bedrock_input_tokens
            total.total_bedrock_output_tokens += item.total_bedrock_output_tokens
            total.total_estimated_cost = round(
                total.total_estimated_cost + item.total_estimated_cost, _COST_DECIMAL_PLACES
            )
            merge_model_usage(total.by_model, item.by_model)
        return total

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_model_usage(
        cls, by_model: dict[str, dict[str, float]], estimated_cost: float | None = None
    ) -> UsageStats:
        """Build from per-model usage, deriving the token totals.

        total_estimated_cost is estimated_cost when given (the record's whole cost,
        including service costs); otherwise it is the sum of the per-model costs.
        """
        return cls(
            total_bedrock_input_tokens=int(sum(e[MODEL_INPUT_TOKENS] for e in by_model.values())),
            total_bedrock_output_tokens=int(sum(e[MODEL_OUTPUT_TOKENS] for e in by_model.values())),
            total_estimated_cost=(
                round(estimated_cost, _COST_DECIMAL_PLACES)
                if estimated_cost is not None
                else round(
                    sum(e[MODEL_ESTIMATED_COST] for e in by_model.values()), _COST_DECIMAL_PLACES
                )
            ),
            by_model=by_model,
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UsageStats:
        """Construct from a flat dict, defaulting missing or null fields to 0."""
        # 'or 0' handles both missing keys and explicit None (e.g. partial S3 writes)
        # using 'or 0' rather than int(data.get(f.name, 0)) to avoid TypeError on None
        return cls(
            total_records=int(data.get("total_records") or 0),
            total_bda_invocations=int(data.get("total_bda_invocations") or 0),
            total_file_size_bytes=int(data.get("total_file_size_bytes") or 0),
            total_bda_pages=int(data.get("total_bda_pages") or 0),
            total_pages_received=int(data.get("total_pages_received") or 0),
            total_bedrock_input_tokens=int(data.get("total_bedrock_input_tokens") or 0),
            total_bedrock_output_tokens=int(data.get("total_bedrock_output_tokens") or 0),
            total_estimated_cost=_to_float(data.get("total_estimated_cost")),
            by_model=_clean_by_model(data.get("by_model")),
        )

    @classmethod
    def from_aggregator(cls, daily_stat: dict[str, Any]) -> UsageStats:
        """Construct from the metrics aggregator's nested format."""
        usage = daily_stat.get("usage_stats", {})
        return cls(
            total_records=int(daily_stat.get("total_records") or 0),
            total_bda_invocations=int(daily_stat.get("total_bda_invocations") or 0),
            total_file_size_bytes=int(usage.get("total_file_size_bytes") or 0),
            total_bda_pages=int(usage.get("total_bda_pages") or 0),
            total_pages_received=int(usage.get("total_pages") or 0),
            total_bedrock_input_tokens=int(usage.get("total_bedrock_input_tokens") or 0),
            total_bedrock_output_tokens=int(usage.get("total_bedrock_output_tokens") or 0),
            total_estimated_cost=_to_float(usage.get("total_estimated_cost")),
            by_model=_clean_by_model(usage.get("by_model")),
        )
