"""DTO for the estimatedCost map key of a per-page billed service."""

from dataclasses import dataclass

from documentai_api.constants.processing import (
    SERVICE_COST_UNIT_PAGES,
    PipelineStep,
    ServiceCostService,
    ServiceCostSubReason,
)


@dataclass(frozen=True)
class ServiceCostKey:
    """estimatedCost key for BDA/Textract page costs.

    Format: "{service}#{pipeline_step}#{operation}#pages". It has the same four-part shape as
    LLM token keys but ends in "pages", so LlmTokenKey.parse ignores it and per-model
    token reporting is unaffected. The value stored under it is the cost in USD.
    """

    service: ServiceCostService
    pipeline_step: PipelineStep
    operation: ServiceCostSubReason

    def __str__(self) -> str:
        return f"{self.service}#{self.pipeline_step}#{self.operation}#{SERVICE_COST_UNIT_PAGES}"
