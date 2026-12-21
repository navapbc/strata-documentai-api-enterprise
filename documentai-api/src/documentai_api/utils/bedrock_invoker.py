from typing import Any

from documentai_api.constants.processing import PipelineOperation, PipelineStep
from documentai_api.logging import get_logger
from documentai_api.services.aws_client_factory import AWSClientFactory
from documentai_api.services.bedrock import invoke_model
from documentai_api.utils.ddb import write_tokens_by_model

logger = get_logger(__name__)


def get_bedrock_runtime_client() -> Any:
    """Return the shared Bedrock Runtime boto3 client."""
    return AWSClientFactory.get_bedrock_runtime_client()


def invoke_and_track(
    *,
    model_id: str,
    messages: list[Any],
    ddb_key: str,
    pipeline_step: PipelineStep,
    operation: PipelineOperation,
    max_tokens: int = 256,
    temperature: float | None = None,
    system: list[Any] | None = None,
) -> Any:
    response = invoke_model(
        model_id=model_id,
        messages=messages,
        max_tokens=max_tokens,
        temperature=temperature,
        system=system,
    )
    if ddb_key:
        try:
            usage = response.get("usage", {})
            write_tokens_by_model(
                ddb_key,
                model_id,
                pipeline_step,
                operation,
                usage.get("inputTokens", 0),
                usage.get("outputTokens", 0),
            )
        except Exception as e:
            logger.warning(f"Token write failed for {ddb_key}: {e}")
    return response
