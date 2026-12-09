"""DTOs for per-document LLM token usage."""

from dataclasses import dataclass
from typing import Self

from documentai_api.constants.processing import LlmTokenDirection


@dataclass(frozen=True)
class LlmTokenKey:
    """DDB map key for a per-model, per-pipeline-step token count.

    Format: "{model}#{pipeline_step}#{operation}#{direction}"
    Legacy format (2-part nested map) is handled in parse() for backwards compatibility.
    """

    model_id: str
    pipeline_step: str
    operation: str
    direction: LlmTokenDirection

    def __str__(self) -> str:
        return f"{self.model_id}#{self.pipeline_step}#{self.operation}#{self.direction}"

    @property
    def is_input(self) -> bool:
        return self.direction == LlmTokenDirection.IN

    @property
    def is_output(self) -> bool:
        return self.direction == LlmTokenDirection.OUT

    @classmethod
    def parse(cls, raw_key: str) -> Self | None:
        """Parse a raw DDB key, returning None for anything not in the current format.

        Current format: {model}#{pipeline_step}#{operation}#{direction} (4 parts, direction in/out)
        Legacy format: {model}#{operation} nested map -> returns None
        Anything else, including a 4-part key with an unknown direction, also returns None.
        """
        parts = raw_key.split("#")
        if len(parts) != 4 or parts[3] not in {d.value for d in LlmTokenDirection}:
            return None
        model_id, pipeline_step, operation, direction = parts
        return cls(model_id, pipeline_step, operation, LlmTokenDirection(direction))


@dataclass(frozen=True)
class LlmTokenUsage:
    """Token totals for one model + pipeline_step + operation on a document.

    pipeline_step is "" for legacy {model}#{operation} records written before
    usage was split into pipeline_step and operation.
    """

    model_id: str
    pipeline_step: str
    operation: str
    input_tokens: int = 0
    output_tokens: int = 0
