"""Tests for preclassify_document.

Unit tests run always. Integration tests (marked @pytest.mark.integration) call
real Bedrock and require AWS credentials:

    uv run pytest tests/utils/test_preclassification_util.py -m integration
"""

import io
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from pypdf import PdfReader

from documentai_api.constants.defaults import (
    BedrockDefaults,
    PreClassificationDefaults,
    UploadLimits,
)
from documentai_api.utils.preclassification import preclassify_document
from documentai_api.utils.ssm import get_classification_model_id
from tests.helpers.documents import generate_blank_pdf
from tests.helpers.fixtures.paths import TEST_DOCS_DIR

SAMPLE_IMAGE = b"\x89PNG\r\n" + b"\x00" * 100


def _mock_invoke_response(parsed: dict[str, Any]) -> dict[str, Any]:
    return {
        "output": {"message": {"content": [{"text": json.dumps(parsed)}]}},
        "usage": {"inputTokens": 100, "outputTokens": 50},
    }


def _patch_invoke(monkeypatch: pytest.MonkeyPatch, response: dict[str, Any]) -> None:
    monkeypatch.setattr(
        "documentai_api.utils.preclassification.invoke_and_track", lambda **kwargs: response
    )


# =============================================================================
# Unit tests
# =============================================================================


def test_classifies_image_successfully(monkeypatch):
    response = _mock_invoke_response(
        {
            "document_type": "tax_documents",
            "confidence": 0.95,
            "max_document_count_on_page": 1,
        }
    )
    _patch_invoke(monkeypatch, response)

    result = preclassify_document(SAMPLE_IMAGE, "image/png")

    assert result.document_type == "tax_documents"
    assert result.confidence == 0.95
    assert result.max_document_count_on_page == 1


def test_skips_unsupported_content_type():
    result = preclassify_document(SAMPLE_IMAGE, "text/plain")

    assert result.document_type == "other_document"
    assert result.confidence == 0.0
    assert result.max_document_count_on_page == 1


def test_skips_oversized_image():
    large_image = b"\x00" * (int(BedrockDefaults.BDA_MAX_IMAGE_SIZE_BYTES) + 1)

    result = preclassify_document(large_image, "image/jpeg")

    assert result.document_type == "other_document"
    assert result.confidence == 0.0


def test_pdf_not_subject_to_image_size_limit(monkeypatch):
    """PDFs bypass the image size check - BDA handles large PDFs natively."""
    large_pdf = b"%PDF-1.4" + b"\x00" * (int(BedrockDefaults.BDA_MAX_IMAGE_SIZE_BYTES) + 1)
    response = _mock_invoke_response(
        {
            "document_type": "tax_documents",
            "confidence": 0.9,
            "max_document_count_on_page": 1,
        }
    )
    _patch_invoke(monkeypatch, response)

    result = preclassify_document(large_pdf, "application/pdf")

    assert result.document_type == "tax_documents"


@pytest.mark.parametrize("document_type", ["W-2", "pay stub", "driver's license", "bank statement"])
def test_free_form_document_types_pass_through(monkeypatch, document_type):
    """Free-form document_type values are returned as-is without normalization."""
    response = _mock_invoke_response(
        {
            "document_type": document_type,
            "confidence": 0.9,
            "max_document_count_on_page": 1,
            "category_match": True,
        }
    )
    _patch_invoke(monkeypatch, response)

    result = preclassify_document(SAMPLE_IMAGE, "image/png")

    assert result.document_type == document_type


def test_other_document_is_valid_type(monkeypatch):
    response = _mock_invoke_response(
        {
            "document_type": "other_document",
            "confidence": 0.6,
            "max_document_count_on_page": 1,
        }
    )
    _patch_invoke(monkeypatch, response)

    result = preclassify_document(SAMPLE_IMAGE, "image/png")

    assert result.document_type == "other_document"
    assert result.confidence == 0.6


def test_unrecognized_type_passes_through(monkeypatch):
    response = _mock_invoke_response(
        {
            "document_type": "system_reject",
            "confidence": 0.9,
            "max_document_count_on_page": 0,
        }
    )
    _patch_invoke(monkeypatch, response)

    result = preclassify_document(SAMPLE_IMAGE, "image/png")

    assert result.document_type == "system_reject"


def test_invocation_failure_returns_default(monkeypatch):
    monkeypatch.setattr(
        "documentai_api.utils.preclassification.invoke_and_track",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("Bedrock timeout")),
    )

    result = preclassify_document(SAMPLE_IMAGE, "image/png")

    assert result.document_type == "other_document"
    assert result.confidence == 0.0


def test_invalid_json_response_returns_default(monkeypatch):
    monkeypatch.setattr(
        "documentai_api.utils.preclassification.invoke_and_track",
        lambda **kwargs: {
            "output": {"message": {"content": [{"text": "not valid json"}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        },
    )

    result = preclassify_document(SAMPLE_IMAGE, "image/png")

    assert result.document_type == "other_document"
    assert result.confidence == 0.0


def test_non_object_json_response_returns_default(monkeypatch):
    """A well-formed but non-object JSON output (e.g. a list) fails schema validation."""
    monkeypatch.setattr(
        "documentai_api.utils.preclassification.invoke_and_track",
        lambda **kwargs: {
            "output": {"message": {"content": [{"text": '["tax_documents", 0.9]'}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        },
    )

    result = preclassify_document(SAMPLE_IMAGE, "image/png")

    assert result.document_type == "other_document"
    assert result.confidence == 0.0


def test_parse_defaults_when_fields_missing(monkeypatch):
    """Pydantic defaults fill in when model omits fields."""
    response = _mock_invoke_response({"document_type": "tax_documents"})
    _patch_invoke(monkeypatch, response)

    result = preclassify_document(SAMPLE_IMAGE, "image/png")

    assert result.document_type == "tax_documents"
    assert result.confidence == 0.0
    assert result.max_document_count_on_page == 1


def test_empty_document_bytes(monkeypatch):
    """Empty bytes still go through - model will return an unrecognized type."""
    response = _mock_invoke_response(
        {
            "document_type": "system_reject",
            "confidence": 0.9,
            "max_document_count_on_page": 0,
        }
    )
    _patch_invoke(monkeypatch, response)

    result = preclassify_document(b"", "image/png")

    assert result.document_type == "system_reject"


def test_prompt_includes_category_match_placeholder():
    prompt = PreClassificationDefaults.PROMPT
    assert "category_match" in prompt
    assert "{user_category}" in prompt


@pytest.mark.parametrize(
    ("content_type", "expected_format"),
    [
        ("image/jpeg", "jpeg"),
        ("image/png", "png"),
        ("image/gif", "gif"),
        ("image/webp", "webp"),
    ],
)
def test_image_content_type_format_extraction(monkeypatch, content_type, expected_format):
    captured = {}

    def capture_invoke(**kwargs):
        captured["messages"] = kwargs["messages"]
        return _mock_invoke_response(
            {
                "document_type": "tax_documents",
                "confidence": 0.9,
                "max_document_count_on_page": 1,
            }
        )

    monkeypatch.setattr("documentai_api.utils.preclassification.invoke_and_track", capture_invoke)

    preclassify_document(SAMPLE_IMAGE, content_type)

    assert captured["messages"][0]["content"][0]["image"]["format"] == expected_format


def test_pdf_uses_document_block(monkeypatch):
    captured = {}

    def capture_invoke(**kwargs):
        captured["messages"] = kwargs["messages"]
        return _mock_invoke_response(
            {
                "document_type": "tax_documents",
                "confidence": 0.9,
                "max_document_count_on_page": 1,
            }
        )

    monkeypatch.setattr("documentai_api.utils.preclassification.invoke_and_track", capture_invoke)

    pdf_bytes = b"%PDF-1.4 fake"
    preclassify_document(pdf_bytes, "application/pdf")

    doc_block = captured["messages"][0]["content"][0]
    assert doc_block["document"]["format"] == "pdf"
    assert doc_block["document"]["name"] == "document"
    assert doc_block["document"]["source"]["bytes"] == pdf_bytes


def test_corrupt_pdf_falls_back_to_original_bytes(monkeypatch):
    """A malformed PDF bypasses truncation and still reaches Bedrock."""
    captured = {}

    def capture_invoke(**kwargs):
        captured["messages"] = kwargs["messages"]
        return _mock_invoke_response(
            {"document_type": "other_document", "confidence": 0.0, "max_document_count_on_page": 1}
        )

    monkeypatch.setattr("documentai_api.utils.preclassification.invoke_and_track", capture_invoke)

    bad_pdf = b"%PDF-1.4 this is not a real pdf"
    preclassify_document(bad_pdf, "application/pdf")

    sent_bytes = captured["messages"][0]["content"][0]["document"]["source"]["bytes"]
    assert sent_bytes is bad_pdf


@pytest.fixture
def small_window(monkeypatch):
    """Window of 2 so a PDF within the page limit still splits into several windows."""
    monkeypatch.setattr(PreClassificationDefaults, "PAGES_PER_CLASSIFICATION_CALL", 2)


# =============================================================================
# Multi-chunk PDF tests
# =============================================================================


@pytest.mark.usefixtures("small_window")
def test_multi_chunk_all_chunks_fail_returns_default(monkeypatch):
    """When every chunk fails, returns other_document at 0.0."""
    monkeypatch.setattr(
        "documentai_api.utils.preclassification.invoke_and_track",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("Bedrock timeout")),
    )

    pdf = generate_blank_pdf(num_pages=PreClassificationDefaults.PAGES_PER_CLASSIFICATION_CALL + 1)
    result = preclassify_document(pdf, "application/pdf")

    assert result.document_type == "other_document"
    assert result.confidence == 0.0


@pytest.mark.usefixtures("small_window")
def test_multi_chunk_pdf_calls_invoke_once_per_chunk(monkeypatch):
    """A PDF longer than PAGES_PER_CLASSIFICATION_CALL spawns one invoke call per window.

    Input is truncated to MAX_PAGES_PER_DOCUMENT first, so the 7-page input is classified
    as 5 pages: windows of 2 give 3 windows.
    """
    call_count = [0]

    def counting_invoke(**kwargs):
        call_count[0] += 1
        return _mock_invoke_response(
            {"document_type": "tax_documents", "confidence": 0.9, "max_document_count_on_page": 1}
        )

    monkeypatch.setattr("documentai_api.utils.preclassification.invoke_and_track", counting_invoke)

    pdf = generate_blank_pdf(num_pages=7)
    result = preclassify_document(pdf, "application/pdf")

    assert call_count[0] == 3
    assert result.document_type == "tax_documents"


@pytest.mark.usefixtures("small_window")
def test_multi_chunk_one_chunk_fails_does_not_flag_inconsistency(monkeypatch):
    """A failed chunk (None) is excluded from type comparison."""
    responses = [
        _mock_invoke_response(
            {"document_type": "tax_documents", "confidence": 0.9, "max_document_count_on_page": 1}
        ),
        {  # simulates a Bedrock error -> _invoke_preclassification returns None
            "output": {"message": {"content": [{"text": "not json"}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        },
    ]
    call_index = [0]

    def sequential_invoke(**kwargs):
        resp = responses[min(call_index[0], len(responses) - 1)]
        call_index[0] += 1
        return resp

    monkeypatch.setattr(
        "documentai_api.utils.preclassification.invoke_and_track", sequential_invoke
    )

    pdf = generate_blank_pdf(num_pages=PreClassificationDefaults.PAGES_PER_CLASSIFICATION_CALL + 1)
    result = preclassify_document(pdf, "application/pdf")

    assert result.document_type == "tax_documents"
    assert result.has_multipage_inconsistency is False


def _sequential_invoke(monkeypatch: pytest.MonkeyPatch, payloads: list[dict[str, Any]]) -> None:
    responses = [_mock_invoke_response(p) for p in payloads]
    call_index = [0]

    def sequential_invoke(**kwargs):
        resp = responses[min(call_index[0], len(responses) - 1)]
        call_index[0] += 1
        return resp

    monkeypatch.setattr(
        "documentai_api.utils.preclassification.invoke_and_track", sequential_invoke
    )


@pytest.mark.usefixtures("small_window")
def test_multi_chunk_type_mismatch_alone_does_not_flag_inconsistency(monkeypatch):
    """document_type is free text, so differing labels across windows are not compared."""
    _sequential_invoke(
        monkeypatch,
        [
            {
                "document_type": "application form",
                "confidence": 0.9,
                "max_document_count_on_page": 1,
            },
            {
                "document_type": "privacy notice",
                "confidence": 0.85,
                "max_document_count_on_page": 1,
            },
        ],
    )

    pdf = generate_blank_pdf(num_pages=PreClassificationDefaults.PAGES_PER_CLASSIFICATION_CALL + 1)
    result = preclassify_document(pdf, "application/pdf")

    assert result.has_multipage_inconsistency is False
    assert result.document_type == "application form"  # first successful chunk


@pytest.mark.usefixtures("small_window")
def test_multi_chunk_flagged_window_flags_inconsistency_with_its_reason(monkeypatch):
    """A window's own multipage-consistency flag is carried through, with its reason."""
    _sequential_invoke(
        monkeypatch,
        [
            {"document_type": "w2", "confidence": 0.9, "max_document_count_on_page": 1},
            {
                "document_type": "w2",
                "confidence": 0.9,
                "max_document_count_on_page": 1,
                "has_multipage_inconsistency": True,
                "has_multipage_inconsistency_reason": "page 4 is for a different person",
            },
        ],
    )

    pdf = generate_blank_pdf(num_pages=PreClassificationDefaults.PAGES_PER_CLASSIFICATION_CALL + 1)
    result = preclassify_document(pdf, "application/pdf")

    assert result.has_multipage_inconsistency is True
    assert result.has_multipage_inconsistency_reason == "page 4 is for a different person"


def test_pdf_longer_than_page_limit_is_truncated_before_classification(monkeypatch):
    """Pages beyond MAX_PAGES_PER_DOCUMENT (never read by BDA) are not classified."""
    seen_pages = []

    def capturing_invoke(**kwargs):
        doc = kwargs["messages"][0]["content"][0]["document"]["source"]["bytes"]
        seen_pages.append(len(PdfReader(io.BytesIO(doc)).pages))
        return _mock_invoke_response(
            {"document_type": "tax_documents", "confidence": 0.9, "max_document_count_on_page": 1}
        )

    monkeypatch.setattr("documentai_api.utils.preclassification.invoke_and_track", capturing_invoke)

    preclassify_document(generate_blank_pdf(num_pages=32), "application/pdf")

    assert seen_pages == [int(UploadLimits.MAX_PAGES_PER_DOCUMENT)]


@pytest.mark.usefixtures("small_window")
def test_multi_chunk_token_sums(monkeypatch, ddb_doc_metadata_table):
    """Tokens from each chunk are added, not overwritten."""
    from documentai_api.constants.processing import PipelineOperation, PipelineStep
    from documentai_api.dtos.llm_usage import LlmTokenUsage
    from documentai_api.schemas.document_metadata import DocumentMetadata
    from documentai_api.utils import ddb as ddb_util

    object_key = "multi-chunk-tokens"
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: object_key,
            DocumentMetadata.TOKENS_BY_MODEL: {},
            DocumentMetadata.ESTIMATED_COST: {},
        }
    )

    monkeypatch.setattr(
        "documentai_api.utils.preclassification.get_classification_model_id",
        lambda: "us.amazon.nova-pro-v1:0",
    )

    def counting_invoke(**kwargs):
        return {
            "output": {
                "message": {
                    "content": [
                        {
                            "text": json.dumps(
                                {
                                    "document_type": "tax_documents",
                                    "confidence": 0.9,
                                    "max_document_count_on_page": 1,
                                }
                            )
                        }
                    ]
                }
            },
            "usage": {"inputTokens": 100, "outputTokens": 50},
        }

    # Patch below invoke_and_track so its real token write runs.
    monkeypatch.setattr("documentai_api.utils.bedrock_invoker.invoke_model", counting_invoke)

    # Chunks write from worker threads; real DDB applies concurrent ADDs atomically,
    # the in-memory test table may not, so serialize the writes here.
    write_lock = threading.Lock()
    real_write = ddb_util.write_tokens_by_model

    def serialized_write(*args, **kwargs):
        with write_lock:
            real_write(*args, **kwargs)

    monkeypatch.setattr(
        "documentai_api.utils.bedrock_invoker.write_tokens_by_model", serialized_write
    )

    pages = PreClassificationDefaults.PAGES_PER_CLASSIFICATION_CALL * 2
    pdf = generate_blank_pdf(num_pages=pages)
    result = preclassify_document(pdf, "application/pdf", ddb_key=object_key)

    assert result.document_type == "tax_documents"

    assert ddb_util.get_token_usage_by_reason(object_key) == [
        LlmTokenUsage(
            "us.amazon.nova-pro-v1:0",
            PipelineStep.PRECLASSIFICATION,
            PipelineOperation.CLASSIFICATION,
            input_tokens=200,
            output_tokens=100,
        )
    ]


def test_message_structure(monkeypatch):
    """Verify message has user role, content block first, prompt second."""
    captured = {}

    def capture_invoke(**kwargs):
        captured["messages"] = kwargs["messages"]
        captured["max_tokens"] = kwargs.get("max_tokens")
        return _mock_invoke_response(
            {
                "document_type": "tax_documents",
                "confidence": 0.9,
                "max_document_count_on_page": 1,
            }
        )

    monkeypatch.setattr("documentai_api.utils.preclassification.invoke_and_track", capture_invoke)

    preclassify_document(SAMPLE_IMAGE, "image/png")

    msg = captured["messages"][0]
    assert msg["role"] == "user"
    assert len(msg["content"]) == 2
    assert "image" in msg["content"][0] or "document" in msg["content"][0]
    assert "text" in msg["content"][1]


def test_confidence_clamped_to_0_1(monkeypatch):
    """Out-of-range confidence values are clamped."""
    response = _mock_invoke_response(
        {
            "document_type": "tax_documents",
            "confidence": 1.5,
            "max_document_count_on_page": 1,
        }
    )
    _patch_invoke(monkeypatch, response)
    result = preclassify_document(SAMPLE_IMAGE, "image/png")
    assert result.confidence == 1.0

    response = _mock_invoke_response(
        {
            "document_type": "tax_documents",
            "confidence": -0.5,
            "max_document_count_on_page": 1,
        }
    )
    _patch_invoke(monkeypatch, response)
    result = preclassify_document(SAMPLE_IMAGE, "image/png")
    assert result.confidence == 0.0


def test_document_count_clamped_to_non_negative(monkeypatch):
    """Negative max_document_count_on_page is clamped to 0."""
    response = _mock_invoke_response(
        {
            "document_type": "tax_documents",
            "confidence": 0.9,
            "max_document_count_on_page": -1,
        }
    )
    _patch_invoke(monkeypatch, response)
    result = preclassify_document(SAMPLE_IMAGE, "image/png")
    assert result.max_document_count_on_page == 0


def test_has_multipage_inconsistency_parsed_from_response(monkeypatch):
    """has_multipage_inconsistency is parsed and passed through from the LLM response."""
    response = _mock_invoke_response(
        {
            "document_type": "multipage",
            "confidence": 0.9,
            "max_document_count_on_page": 1,
            "has_multipage_inconsistency": True,
        }
    )
    _patch_invoke(monkeypatch, response)
    result = preclassify_document(SAMPLE_IMAGE, "image/png")
    assert result.has_multipage_inconsistency is True


def test_has_multipage_inconsistency_defaults_to_false(monkeypatch):
    """When has_multipage_inconsistency is absent from the response, defaults to False."""
    response = _mock_invoke_response(
        {"document_type": "W2", "confidence": 0.9, "max_document_count_on_page": 1}
    )
    _patch_invoke(monkeypatch, response)
    result = preclassify_document(SAMPLE_IMAGE, "image/png")
    assert result.has_multipage_inconsistency is False


def test_get_model_id_uses_default(monkeypatch):
    """When no SSM param configured, returns the default model ID."""
    monkeypatch.setattr(
        "documentai_api.utils.ssm.get_env_config",
        lambda: type("C", (), {"bedrock_classification_model_id_param": None})(),
    )

    result = get_classification_model_id()
    assert result == PreClassificationDefaults.MODEL_ID


def test_get_model_id_reads_ssm(monkeypatch):
    """When SSM param is configured, reads model ID from SSM."""
    monkeypatch.setattr(
        "documentai_api.utils.ssm.get_env_config",
        lambda: type("C", (), {"bedrock_classification_model_id_param": "/test/model"})(),
    )
    monkeypatch.setattr(
        "documentai_api.utils.ssm._get_parameter_value",
        lambda name, default=None: "us.amazon.nova-pro-v1:0",
    )

    result = get_classification_model_id()
    assert result == "us.amazon.nova-pro-v1:0"


def test_invoke_uses_max_tokens(monkeypatch):
    """Verify invoke_and_track is called with max_tokens=256."""
    captured = {}

    def mock_invoke_and_track(
        *,
        model_id,
        messages,
        ddb_key,
        pipeline_step,
        operation,
        max_tokens=256,
        temperature=None,
        system=None,
    ):
        captured["max_tokens"] = max_tokens
        captured["model_id"] = model_id
        captured["temperature"] = temperature
        return {
            "output": {
                "message": {
                    "content": [
                        {
                            "text": '{"document_type": "tax_documents", "confidence": 0.9, "max_document_count_on_page": 1}'
                        }
                    ]
                }
            },
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }

    monkeypatch.setattr(
        "documentai_api.utils.preclassification.invoke_and_track", mock_invoke_and_track
    )
    monkeypatch.setattr(
        "documentai_api.utils.preclassification.get_classification_model_id", lambda: "test-model"
    )

    preclassify_document(SAMPLE_IMAGE, "image/png")

    assert captured["max_tokens"] == 256
    assert captured["model_id"] == "test-model"


# =============================================================================
# Integration tests - call real Bedrock API
# =============================================================================

EXPECTED_FILE = TEST_DOCS_DIR / "expected.json"

CONTENT_TYPE_MAP = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".pdf": "application/pdf",
}


def _load_expected() -> dict[str, Any]:
    if not EXPECTED_FILE.exists():
        return {}
    with open(EXPECTED_FILE) as f:
        return json.load(f)


def _get_content_type(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    return CONTENT_TYPE_MAP.get(ext, "application/octet-stream")


_expected_items: list[tuple[str, str]] = [
    (k, v["preclassificationCategory"]) for k, v in _load_expected().items()
]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("filename", "expected_category"),
    _expected_items
    or [pytest.param("skip", "skip", marks=pytest.mark.skip(reason="No test fixtures"))],
)
def test_preclassify_real_document(filename, expected_category, monkeypatch, real_aws_credentials):
    """Classify a real document and assert it routes to the correct category."""
    monkeypatch.setattr(
        "documentai_api.utils.preclassification.get_classification_model_id",
        lambda: "us.amazon.nova-lite-v1:0",
    )

    filepath = TEST_DOCS_DIR / filename
    if not filepath.exists():
        pytest.skip(f"Test fixture not found: {filepath}")

    document_bytes = filepath.read_bytes()
    content_type = _get_content_type(filename)

    result = preclassify_document(document_bytes, content_type)

    assert result.document_type == expected_category, (
        f"{filename}: expected {expected_category}, got {result.document_type} "
        f"(confidence={result.confidence})"
    )
    assert result.confidence >= 0.5, f"{filename}: confidence too low: {result.confidence}"
    assert result.max_document_count_on_page >= 1
