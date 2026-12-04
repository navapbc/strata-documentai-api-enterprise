"""Forms processor: writes extraction output. Returns ProcessorResult."""

from documentai_api.constants.processing import ExtractMethod
from documentai_api.dtos.extraction import ExtractionResult
from documentai_api.dtos.processing import ProcessorResult
from documentai_api.logging import get_logger
from documentai_api.utils.s3 import write_extraction_output

logger = get_logger(__name__)


def process_form_result(
    ddb_key: str,
    result: ExtractionResult,
    tenant_id: str,
    batch_id: str | None = None,
    result_processor_started_at: str | None = None,
) -> ProcessorResult:
    """Write tenant-scoped extraction output. Returns ProcessorResult."""
    if not result.body:
        raise ValueError(f"ExtractionResult for {ddb_key} has no body")

    output_uri = write_extraction_output(
        tenant_id=tenant_id,
        extraction_method=ExtractMethod.TEXTRACT.value,
        file_name=ddb_key,
        body=result.body,
        content_type="application/json",
    )

    return ProcessorResult(
        object_key=ddb_key,
        tenant_id=tenant_id,
        batch_id=batch_id,
        result_processor_started_at=result_processor_started_at,
        extraction_result=result,
        output_uri=output_uri,
    )
