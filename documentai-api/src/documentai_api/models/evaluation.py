from documentai_api.models.base import BaseApiResponse
from documentai_api.utils.response_codes import ResponseCodes


class EvaluationEntry(BaseApiResponse):
    status: str
    reason: str | None = None


class EvaluationResponse(BaseApiResponse):
    job_id: str
    created_at: str | None
    response_code: ResponseCodes | None
    response_code_description: str | None
    evaluations: dict[str, EvaluationEntry]
