import pytest

from documentai_api.constants.processing import TextractOperation
from documentai_api.utils.llm_cost import compute_bda_cost, compute_llm_cost, compute_textract_cost


@pytest.mark.parametrize(
    ("model_id", "input_tokens", "output_tokens", "expected"),
    [
        # us.amazon.nova-pro-v1:0 — input: $0.80/1M, output: $3.20/1M
        ("us.amazon.nova-pro-v1:0", 1_234, 567, (1_234 * 0.80 + 567 * 3.20) / 1_000_000),
        # us.amazon.nova-lite-v1:0 — input: $0.06/1M, output: $0.24/1M
        ("us.amazon.nova-lite-v1:0", 8_901, 2_345, (8_901 * 0.06 + 2_345 * 0.24) / 1_000_000),
        # us.amazon.nova-micro-v1:0 — input: $0.035/1M, output: $0.14/1M
        ("us.amazon.nova-micro-v1:0", 4_567, 891, (4_567 * 0.035 + 891 * 0.14) / 1_000_000),
        # us.amazon.nova-2-lite-v1:0 — input: $0.33/1M, output: $2.75/1M
        ("us.amazon.nova-2-lite-v1:0", 3_210, 6_789, (3_210 * 0.33 + 6_789 * 2.75) / 1_000_000),
        # zero tokens
        ("us.amazon.nova-pro-v1:0", 0, 0, 0.0),
    ],
)
def test_compute_llm_cost(model_id, input_tokens, output_tokens, expected):
    assert compute_llm_cost(model_id, input_tokens, output_tokens) == pytest.approx(expected)


def test_compute_llm_cost_unknown_model_returns_none():
    assert compute_llm_cost("unknown-model", input_tokens=1_234, output_tokens=567) is None


@pytest.mark.parametrize(
    ("operation", "pages", "expected"),
    [
        (TextractOperation.ANALYZE_ID, 3, 3 * 0.025),
        (TextractOperation.ANALYZE_DOCUMENT_LAYOUT, 3, 3 * 0.004),
        (TextractOperation.ANALYZE_DOCUMENT_FORMS, 3, 3 * 0.05),
        (TextractOperation.ANALYZE_DOCUMENT_TABLES, 3, 3 * 0.015),
        (TextractOperation.DETECT_DOCUMENT_TEXT, 3, 3 * 0.0015),
        (TextractOperation.ANALYZE_DOCUMENT_LAYOUT, 0, 0.0),
    ],
)
def test_compute_textract_cost(operation, pages, expected):
    assert compute_textract_cost(pages, operation) == pytest.approx(expected)


def test_compute_textract_cost_defaults_to_analyze_id():
    assert compute_textract_cost(2) == pytest.approx(2 * 0.025)


@pytest.mark.parametrize(
    ("is_custom", "expected"),
    [(False, 5 * 0.01), (True, 5 * 0.04)],
)
def test_compute_bda_cost(is_custom, expected):
    assert compute_bda_cost(5, is_custom) == pytest.approx(expected)


def test_compute_service_cost_prices_from_key():
    from documentai_api.constants.processing import (
        PipelineStep,
        ServiceCostService,
        ServiceCostSubReason,
    )
    from documentai_api.dtos.service_cost import ServiceCostKey
    from documentai_api.utils.llm_cost import compute_service_cost

    def key(service, sub):
        return ServiceCostKey(service, PipelineStep.EXTRACTION, sub)

    assert (
        compute_service_cost(key(ServiceCostService.BDA, ServiceCostSubReason.BDA_CUSTOM_OUTPUT), 2)
        == 2 * 0.04
    )
    assert (
        compute_service_cost(
            key(ServiceCostService.BDA, ServiceCostSubReason.BDA_STANDARD_OUTPUT), 2
        )
        == 2 * 0.01
    )
    assert (
        compute_service_cost(key(ServiceCostService.TEXTRACT, ServiceCostSubReason.ANALYZE_ID), 1)
        == 0.025
    )


def test_compute_service_cost_rejects_mismatched_key():
    import pytest

    from documentai_api.constants.processing import (
        PipelineStep,
        ServiceCostService,
        ServiceCostSubReason,
    )
    from documentai_api.dtos.service_cost import ServiceCostKey
    from documentai_api.utils.llm_cost import compute_service_cost

    bad = ServiceCostKey(
        ServiceCostService.BDA, PipelineStep.EXTRACTION, ServiceCostSubReason.ANALYZE_ID
    )
    with pytest.raises(ValueError, match="No pricing"):
        compute_service_cost(bad, 1)
