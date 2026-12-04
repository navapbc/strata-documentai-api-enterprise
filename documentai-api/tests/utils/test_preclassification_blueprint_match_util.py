"""Tests for find_matching_blueprint and _build_blueprint_prompt.

Unit tests run always. Integration tests (marked @pytest.mark.integration) call
real Bedrock and require AWS credentials:

    uv run pytest tests/utils/test_preclassification_blueprint_match_util.py -m integration
"""

import json
from pathlib import Path
from typing import Any

import pytest

from documentai_api.utils.preclassification import (
    _build_blueprint_prompt,
    find_matching_blueprint,
)
from documentai_api.utils.schemas import DocumentSchema, SchemaField
from tests.helpers.fixtures.paths import TEST_DOCS_DIR_HAPPY_PATH

SAMPLE_IMAGE = b"\x89PNG\r\n" + b"\x00" * 100

SAMPLE_SCHEMAS = {
    "W2": DocumentSchema(
        document_type="W2",
        description="IRS W-2 Wage and Tax Statement",
        category="tax_documents",
        fields=[
            SchemaField(name="employer_ein", type="string"),
            SchemaField(name="wages", type="number"),
        ],
    ),
    "paystub": DocumentSchema(
        document_type="paystub",
        description="Employee pay stub",
        category="employment_wages",
        fields=[
            SchemaField(name="employee_name", type="string"),
            SchemaField(name="pay_period", type="string"),
        ],
    ),
}


def _mock_invoke_response(parsed: dict[str, Any]) -> dict[str, Any]:
    return {
        "output": {"message": {"content": [{"text": json.dumps(parsed)}]}},
        "usage": {"inputTokens": 100, "outputTokens": 50},
    }


def _patch_invoke(monkeypatch: pytest.MonkeyPatch, response: dict[str, Any]) -> None:
    monkeypatch.setattr(
        "documentai_api.utils.preclassification.invoke_model", lambda **kwargs: response
    )


# =============================================================================
# Unit tests
# =============================================================================


def test_build_blueprint_prompt_lists_all_types():
    prompt = _build_blueprint_prompt(SAMPLE_SCHEMAS)
    assert "W2" in prompt
    assert "paystub" in prompt
    assert "IRS W-2 Wage and Tax Statement" in prompt
    assert "Employee pay stub" in prompt
    assert "Fields: employer_ein, wages" in prompt
    assert "Fields: employee_name, pay_period" in prompt


def test_build_blueprint_prompt_handles_missing_description():
    schemas = {"receipt": DocumentSchema(document_type="receipt", description="", fields=[])}
    prompt = _build_blueprint_prompt(schemas)
    assert "- receipt" in prompt


def test_find_matching_blueprint_returns_match(monkeypatch):
    response = _mock_invoke_response({"matched_blueprint": "W2", "confidence": 0.92})
    _patch_invoke(monkeypatch, response)
    monkeypatch.setattr("documentai_api.utils.schemas.get_all_schemas", lambda: SAMPLE_SCHEMAS)

    result = find_matching_blueprint(SAMPLE_IMAGE, "image/png")

    assert result.matched_document_type == "W2"
    assert result.confidence == 0.92
    assert result.input_tokens == 100
    assert result.output_tokens == 50
    assert result.duration_seconds is not None


def test_find_matching_blueprint_returns_none_when_no_match(monkeypatch):
    response = _mock_invoke_response({"matched_blueprint": None, "confidence": 0.0})
    _patch_invoke(monkeypatch, response)
    monkeypatch.setattr("documentai_api.utils.schemas.get_all_schemas", lambda: SAMPLE_SCHEMAS)

    result = find_matching_blueprint(SAMPLE_IMAGE, "image/png")

    assert result.matched_document_type is None
    assert result.confidence == 0.0


def test_find_matching_blueprint_rejects_unknown_type(monkeypatch):
    """Model returns a type not in schemas -> treated as no match."""
    response = _mock_invoke_response({"matched_blueprint": "invented_type", "confidence": 0.8})
    _patch_invoke(monkeypatch, response)
    monkeypatch.setattr("documentai_api.utils.schemas.get_all_schemas", lambda: SAMPLE_SCHEMAS)

    result = find_matching_blueprint(SAMPLE_IMAGE, "image/png")

    assert result.matched_document_type is None


def test_find_matching_blueprint_returns_none_when_no_schemas(monkeypatch):
    """No schemas available -> early return with no match."""
    monkeypatch.setattr("documentai_api.utils.schemas.get_all_schemas", lambda: {})

    result = find_matching_blueprint(SAMPLE_IMAGE, "image/png")

    assert result.matched_document_type is None
    assert result.confidence == 0.0


def test_find_matching_blueprint_handles_invocation_failure(monkeypatch):
    monkeypatch.setattr(
        "documentai_api.utils.preclassification.invoke_model",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("timeout")),
    )
    monkeypatch.setattr("documentai_api.utils.schemas.get_all_schemas", lambda: SAMPLE_SCHEMAS)

    result = find_matching_blueprint(SAMPLE_IMAGE, "image/png")

    assert result.matched_document_type is None
    assert result.confidence == 0.0


def test_find_matching_blueprint_handles_invalid_json(monkeypatch):
    bad_response = {
        "output": {"message": {"content": [{"text": "not json at all"}]}},
        "usage": {"inputTokens": 10, "outputTokens": 5},
    }
    _patch_invoke(monkeypatch, bad_response)
    monkeypatch.setattr("documentai_api.utils.schemas.get_all_schemas", lambda: SAMPLE_SCHEMAS)

    result = find_matching_blueprint(SAMPLE_IMAGE, "image/png")

    assert result.matched_document_type is None
    assert result.input_tokens == 10
    assert result.output_tokens == 5


def test_find_matching_blueprint_confidence_clamped(monkeypatch):
    response = _mock_invoke_response({"matched_blueprint": "W2", "confidence": 1.5})
    _patch_invoke(monkeypatch, response)
    monkeypatch.setattr("documentai_api.utils.schemas.get_all_schemas", lambda: SAMPLE_SCHEMAS)

    result = find_matching_blueprint(SAMPLE_IMAGE, "image/png")

    assert result.confidence == 1.0


def test_find_matching_blueprint_uses_pdf_document_block(monkeypatch):
    captured = {}

    def capture_invoke(**kwargs):
        captured["messages"] = kwargs["messages"]
        return _mock_invoke_response({"matched_blueprint": None, "confidence": 0.0})

    monkeypatch.setattr("documentai_api.utils.preclassification.invoke_model", capture_invoke)
    monkeypatch.setattr(
        "documentai_api.utils.preclassification.get_classification_model_id", lambda: "test-model"
    )
    monkeypatch.setattr("documentai_api.utils.schemas.get_all_schemas", lambda: SAMPLE_SCHEMAS)

    find_matching_blueprint(b"%PDF-1.4 fake", "application/pdf")

    doc_block = captured["messages"][0]["content"][0]
    assert "document" in doc_block
    assert doc_block["document"]["format"] == "pdf"


# =============================================================================
# Integration tests - call real Bedrock API
# =============================================================================

CONTENT_TYPE_MAP = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".pdf": "application/pdf",
}

_BLUEPRINT_MATCH_EXPECTATIONS = [
    ("synthetic-tax-w2-wage-statement.png", "W2", "tax_documents"),
    (
        "synthetic-public-benefits-income-proof-pay-statement-rendered.png",
        "Payslip",
        "employment_wages",
    ),
    (
        "synthetic-snap-income-proof-employment-wage-verification-letter-rendered.png",
        "Employment-Verification-Letter",
        "employment_wages",
    ),
    (
        "synthetic-drivers-license-desk-background.jpg",
        "US-drivers-licenses",
        "identity_verification",
    ),
    ("synthetic-wic-adjunctive-eligibility-snap-benefits-letter.jpg", None, "government_benefits"),
    (
        "synthetic-wic-certification-pregnancy-verification-clinic-note.jpg",
        None,
        "government_benefits",
    ),
]


@pytest.fixture
def bda_env(reset_env, monkeypatch):
    """Restore BDA env vars needed for integration tests that call BDA directly."""
    arn = reset_env.get("BDA_PROJECT_ARN")
    if not arn:
        pytest.skip("BDA_PROJECT_ARN not set in environment")
    monkeypatch.setenv("BDA_PROJECT_ARN", arn)
    if "BDA_REGION" in reset_env:
        monkeypatch.setenv("BDA_REGION", reset_env["BDA_REGION"])


@pytest.mark.integration
def test_fetch_schemas_from_bda_has_descriptions(real_aws_credentials, bda_env):
    """Verify fetch_schemas_from_bda() has non-empty descriptions.

    fetch_schemas_from_bda() is used offline by pull-blueprint-schemas.
    get_all_schemas() itself just reads the static file this produces, so it
    no longer talks to BDA at all.
    """
    # itentional lazy import. fetch_schemas_from_bda talks to BDA at import time
    # keeping it local avoids pulling in BDA dependencies during test collection
    # when no AWS credentials are present.
    from documentai_api.utils.schemas import fetch_schemas_from_bda

    schemas = fetch_schemas_from_bda()

    assert len(schemas) > 0, "No schemas returned from BDA"

    missing_descriptions = [
        doc_type for doc_type, schema in schemas.items() if not schema.description
    ]
    assert not missing_descriptions, (
        f"Schemas missing descriptions: {missing_descriptions}. "
        "Blueprint matching prompt needs descriptions to work."
    )

    missing_categories = [doc_type for doc_type, schema in schemas.items() if not schema.category]
    assert not missing_categories, f"Schemas missing category: {missing_categories}"

    print(f"\nSchemas fetched: {len(schemas)} types, all with descriptions")
    for doc_type, schema in schemas.items():
        print(f"  {doc_type}: {schema.description[:60]}...")


@pytest.mark.integration
@pytest.mark.parametrize(
    ("filename", "expected_match", "category"),
    _BLUEPRINT_MATCH_EXPECTATIONS,
)
def test_find_matching_blueprint_real(
    filename, expected_match, category, monkeypatch, real_aws_credentials, bda_env
):
    """Match a real document against the preloaded blueprint schemas via Bedrock."""
    monkeypatch.setattr(
        "documentai_api.utils.preclassification.get_classification_model_id",
        lambda: "us.amazon.nova-lite-v1:0",
    )

    filepath = TEST_DOCS_DIR_HAPPY_PATH / filename
    if not filepath.exists():
        pytest.skip(f"Test fixture not found: {filepath}")

    document_bytes = filepath.read_bytes()
    content_type = CONTENT_TYPE_MAP.get(Path(filename).suffix.lower(), "application/octet-stream")

    result = find_matching_blueprint(document_bytes, content_type, category=category)

    if expected_match is None:
        assert result.matched_document_type is None, (
            f"{filename}: expected no match, got '{result.matched_document_type}' "
            f"(confidence={result.confidence})"
        )
    else:
        assert result.matched_document_type == expected_match, (
            f"{filename}: expected '{expected_match}', got '{result.matched_document_type}' "
            f"(confidence={result.confidence})"
        )
        assert result.confidence >= 0.5, f"{filename}: confidence too low: {result.confidence}"

    assert result.input_tokens is not None
    assert result.input_tokens > 0
    assert result.output_tokens is not None
    assert result.output_tokens > 0
    assert result.duration_seconds is not None
    assert result.duration_seconds > 0

    print(
        f"\n{filename}: matched={result.matched_document_type}, confidence={result.confidence}, "
        f"tokens={result.input_tokens}/{result.output_tokens}, duration={result.duration_seconds}s"
    )
