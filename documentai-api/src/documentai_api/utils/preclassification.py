"""Document preclassification using Bedrock vision models."""

import io
import re
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any

from opentelemetry import trace
from pydantic import BaseModel, ConfigDict, ValidationError
from pypdf import PdfReader

from documentai_api.constants.defaults import (
    BedrockDefaults,
    PreClassificationDefaults,
    UploadLimits,
)
from documentai_api.constants.file_validation import FileValidation
from documentai_api.constants.processing import PipelineOperation, PipelineStep
from documentai_api.dtos.classification import (
    BedrockClassificationResult,
    PreclassificationMatchResult,
)
from documentai_api.forms.spec.registry import get_registry
from documentai_api.logging import get_logger
from documentai_api.services.textract import TextractLine
from documentai_api.utils.bedrock_invoker import invoke_and_track
from documentai_api.utils.otel_context import submit_with_otel_context
from documentai_api.utils.pdf import chunk_pdf, truncate_pdf_to_pages
from documentai_api.utils.schemas import DocumentSchema
from documentai_api.utils.ssm import get_classification_model_id

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)

SUPPORTED_CLASSIFICATION_TYPES = PreClassificationDefaults.SUPPORTED_CONTENT_TYPES
_QUOTE_NORMALIZE = str.maketrans("\u2018\u2019\u201c\u201d", "''\"\"")


class _PreclassificationResponse(BaseModel):
    """Expected shape of the Bedrock vision classifier's JSON output.

    Fields default so a partial or malformed response yields a safe result.
    """

    model_config = ConfigDict(extra="ignore")

    document_type: str = "other_document"
    confidence: float = 0.0
    max_document_count_on_page: int = 1
    max_document_count_on_page_reason: str = ""
    has_multipage_inconsistency: bool = False
    has_multipage_inconsistency_reason: str = ""
    category_match: bool = True
    is_identity_document: bool = False


class _BlueprintMatchResponse(BaseModel):
    """Expected shape of the blueprint matching model's JSON output."""

    model_config = ConfigDict(extra="ignore")

    matched_blueprint: str | None = None
    confidence: float = 0.0


def _is_too_large_for_preclassification(content_type: str, size: int) -> bool:
    return content_type.startswith("image/") and size > int(
        BedrockDefaults.BDA_MAX_IMAGE_SIZE_BYTES
    )


def _build_content_block(document_bytes: bytes, content_type: str) -> dict[str, Any]:
    """Build the Converse API content block for a document or image."""
    if FileValidation.is_pdf_content_type(content_type):
        return {
            "document": {"format": "pdf", "name": "document", "source": {"bytes": document_bytes}}
        }
    return {"image": {"format": content_type.split("/")[1], "source": {"bytes": document_bytes}}}


def _sanitize_category(user_category: str | None) -> str:
    """Strip characters that could break out of the prompt template."""
    if not user_category:
        return "unknown"
    return re.sub(r"[^a-z0-9 _-]", " ", user_category.lower()).strip() or "unknown"


def _prepare_document_bytes(document_bytes: bytes, content_type: str) -> bytes:
    """Truncate PDFs to the first window before sending to Bedrock for blueprint matching."""
    if FileValidation.is_pdf_content_type(content_type):
        return truncate_pdf_to_pages(
            document_bytes, PreClassificationDefaults.PAGES_PER_CLASSIFICATION_CALL
        )
    return document_bytes


def _aggregate_preclassification_results(
    results: list[BedrockClassificationResult | None],
) -> BedrockClassificationResult:
    """Merge per-chunk classification results into a single result.

    - document_type / confidence: from the first successful chunk
    - max_document_count_on_page: max across successful chunks
    - has_multipage_inconsistency: True if any chunk flagged it (document_type is free
      text, so it is not compared across chunks)
    - is_identity_document: True if any chunk flagged it
    - category_match: False if any chunk returned False
    - input_tokens / output_tokens: summed across successful chunks
    - duration_seconds: max across successful chunks (calls run in parallel)
    """
    successful = [r for r in results if r is not None]
    failed_count = len(results) - len(successful)

    if not successful:
        logger.warning("All classification chunks failed")
        return BedrockClassificationResult(
            document_type="other_document", confidence=0.0, max_document_count_on_page=1
        )

    if failed_count:
        logger.warning(f"{failed_count} of {len(results)} classification chunk(s) failed")

    duration_seconds = max(
        (r.duration_seconds for r in successful if r.duration_seconds is not None), default=None
    )

    if len(successful) == 1:
        return successful[0]

    first_chunk = successful[0]
    # Failed chunks are None and excluded from successful, so they don't affect
    # has_multipage_inconsistency - unseen pages are accepted as clean. This is
    # intentional: transient errors shouldn't block processing.
    flagged = next((r for r in successful if r.has_multipage_inconsistency), None)

    return BedrockClassificationResult(
        document_type=first_chunk.document_type,
        confidence=first_chunk.confidence,
        max_document_count_on_page=max(r.max_document_count_on_page for r in successful),
        max_document_count_on_page_reason=first_chunk.max_document_count_on_page_reason,
        has_multipage_inconsistency=flagged is not None,
        has_multipage_inconsistency_reason=(
            flagged.has_multipage_inconsistency_reason
            if flagged is not None
            else first_chunk.has_multipage_inconsistency_reason
        ),
        category_match=(
            None
            if first_chunk.category_match is None
            else all(r.category_match for r in successful if r.category_match is not None)
        ),
        is_identity_document=any(r.is_identity_document for r in successful),
        duration_seconds=duration_seconds,
        model_id=first_chunk.model_id,
    )


def _invoke_preclassification(
    document_bytes: bytes,
    content_type: str,
    user_category: str | None,
    model_id: str,
    ddb_key: str = "",
) -> BedrockClassificationResult | None:
    """Send a single content block to Bedrock and return the parsed result, or None on failure."""
    prompt = PreClassificationDefaults.PROMPT.replace(
        "{user_category}", _sanitize_category(user_category)
    )
    messages = [
        {
            "role": "user",
            "content": [_build_content_block(document_bytes, content_type), {"text": prompt}],
        }
    ]
    try:
        start = time.time()
        with tracer.start_as_current_span("bedrock.preclassify") as span:
            span.set_attribute("bedrock.model_id", model_id)
            span.set_attribute("document.content_type", content_type)
            response = invoke_and_track(
                messages=messages,
                model_id=model_id,
                ddb_key=ddb_key,
                pipeline_step=PipelineStep.PRECLASSIFICATION,
                operation=PipelineOperation.CLASSIFICATION,
            )
        elapsed = round(time.time() - start, 2)

        text = response["output"]["message"]["content"][0]["text"]

        try:
            parsed = _PreclassificationResponse.model_validate_json(text)
        except ValidationError as e:
            logger.warning(f"Bedrock classification returned output failing schema validation: {e}")
            return None

        classification = BedrockClassificationResult(
            document_type=parsed.document_type,
            confidence=max(0.0, min(1.0, parsed.confidence)),
            max_document_count_on_page=max(0, parsed.max_document_count_on_page),
            max_document_count_on_page_reason=parsed.max_document_count_on_page_reason,
            has_multipage_inconsistency=parsed.has_multipage_inconsistency,
            has_multipage_inconsistency_reason=parsed.has_multipage_inconsistency_reason,
            category_match=parsed.category_match if user_category else None,
            is_identity_document=parsed.is_identity_document,
            duration_seconds=Decimal(str(elapsed)),
            model_id=model_id,
        )

        logger.info(
            f"Pre-classification complete in {elapsed}s: "
            f"type={classification.document_type}, "
            f"confidence={classification.confidence}, "
            f"max_document_count_on_page={classification.max_document_count_on_page}, "
            f"user_category={user_category}, "
            f"category_match={classification.category_match}"
        )
        return classification
    except Exception as e:
        logger.error(f"Document preclassification error for content_type={content_type}: {e}")
        return None


def preclassify_document(
    document_bytes: bytes, content_type: str, user_category: str | None = None, ddb_key: str = ""
) -> BedrockClassificationResult:
    """Classify document type and count using Bedrock vision model."""
    if content_type not in SUPPORTED_CLASSIFICATION_TYPES:
        logger.info(f"Unsupported content type for classification: {content_type}")
        return BedrockClassificationResult(
            document_type="other_document", confidence=0.0, max_document_count_on_page=1
        )

    if _is_too_large_for_preclassification(content_type, len(document_bytes)):
        logger.info("Image exceeds 5MB, skipping classification")
        return BedrockClassificationResult(
            document_type="other_document", confidence=0.0, max_document_count_on_page=1
        )

    if FileValidation.is_pdf_content_type(content_type):
        # BDA only reads the first MAX_PAGES_PER_DOCUMENT pages, so classify only those.
        document_bytes = truncate_pdf_to_pages(
            document_bytes, int(UploadLimits.MAX_PAGES_PER_DOCUMENT)
        )
        with tracer.start_as_current_span("pdf.chunk_for_classification") as chunk_span:
            chunks = chunk_pdf(
                document_bytes, PreClassificationDefaults.PAGES_PER_CLASSIFICATION_CALL
            )
            chunk_span.set_attribute("pdf.chunk_count", len(chunks))
        max_workers = min(len(chunks), PreClassificationDefaults.MAX_CLASSIFICATION_WORKERS)
        model_id = get_classification_model_id()
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [
                submit_with_otel_context(
                    executor,
                    _invoke_preclassification,
                    chunk,
                    content_type,
                    user_category,
                    model_id,
                    ddb_key,
                )
                for chunk in chunks
            ]
        return _aggregate_preclassification_results([f.result() for f in futures])
    else:
        result = _invoke_preclassification(
            document_bytes, content_type, user_category, get_classification_model_id(), ddb_key
        )
        if result is None:
            return BedrockClassificationResult(
                document_type="other_document", confidence=0.0, max_document_count_on_page=1
            )
        return result


def _extract_pdf_page_lines(pdf_bytes: bytes) -> list[list[str]]:
    """Extract embedded text lines per page from a digital PDF without any network call.

    Reads at most MAX_PAGES_PER_DOCUMENT pages. Returns an empty list for
    scanned/image-only PDFs or on any parse error.
    """
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        result: list[list[str]] = []
        for page in reader.pages[: int(UploadLimits.MAX_PAGES_PER_DOCUMENT)]:
            text = page.extract_text() or ""
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            result.append(lines)
        return result
    except Exception as e:
        logger.debug(f"PDF text extraction failed, falling through to vision: {e}")
        return []


def _normalize(text: str) -> str:
    """Normalize typographic quotes to ASCII and collapse whitespace for phrase matching."""
    return re.sub(r"\s+", " ", text.translate(_QUOTE_NORMALIZE))


def try_text_match_standard_form(
    file_bytes: bytes,
    content_type: str,
    ocr_lines: list[TextractLine] | None = None,
) -> PreclassificationMatchResult | None:
    """Attempt a cheap text-only standard-form match before invoking vision models.

    Extracts embedded text from the PDF and checks each revision's key_phrase groups.
    For scanned PDFs or images, falls back to ocr_lines (Textract LINE blocks) if provided.
    A revision matches if all phrases in at least one page group are present in the doc.
    Returns a result with missing_pages populated when some but not all groups matched.
    Returns None when no text is available or no form matches.
    """
    doc_lines: set[str] = set()

    if FileValidation.is_pdf_content_type(content_type):
        page_lines = _extract_pdf_page_lines(file_bytes)
        if page_lines:
            doc_lines = {_normalize(line) for page in page_lines for line in page}

    if not doc_lines and ocr_lines:
        doc_lines = {_normalize(ln.text) for ln in ocr_lines}

    if not doc_lines:
        return None

    for form_id, form in get_registry().items():
        for rev in form.revisions:
            if not rev.key_phrases:
                continue

            matched_pages = [
                group.page
                for group in rev.key_phrases
                if all(_normalize(phrase) in doc_lines for phrase in group.phrases)
            ]

            if not matched_pages:
                continue

            all_pages = [group.page for group in rev.key_phrases]
            missing_pages = sorted(set(all_pages) - set(matched_pages))

            document_type = rev.document_type or f"{form_id} {rev.revision}"
            if missing_pages:
                logger.info(
                    f"Text-based partial standard form match: {document_type!r} "
                    f"(missing pages: {missing_pages})"
                )
            else:
                logger.info(f"Text-based standard form match: {document_type!r} (skipping vision)")

            return PreclassificationMatchResult(
                matched_document_type=document_type,
                confidence=1.0,
                category=form_id,
                missing_pages=missing_pages,
            )

    return None


def _build_blueprint_prompt(schemas: dict[str, DocumentSchema]) -> str:
    """Build a prompt listing all blueprints for the model to evaluate against."""
    lines = [
        "You are an expert document classification system.",
        "",
        "Perform this evaluation step-by-step:",
        "1. Examine the document and the categories listed below.",
        "2. Pick the single category whose description best matches the document.",
        "3. Copy that category's label EXACTLY character-for-character into matched_blueprint -",
        '   the text immediately after "- " and before the colon. Do not paraphrase, translate,',
        "   reformat, or change capitalization, hyphenation, or pluralization.",
        '4. If no category fits, set matched_blueprint to "OTHER".',
        "",
        "Then, output your final answer strictly as a raw JSON object with no markdown formatting or backticks:",
        "{",
        '  "matched_blueprint": "<category label copied exactly, or OTHER>",',
        '  "confidence": <float between 0.0 and 1.0>',
        "}",
        "",
        "Categories:",
        "",
    ]

    for doc_type, schema in schemas.items():
        desc = schema.description
        lines.append(f"- {doc_type}: {desc}" if desc else f"- {doc_type}")

        fields = schema.fields

        if fields:
            field_names = ", ".join(f.name for f in fields)
            lines.append(f"  Fields: {field_names}")

    return "\n".join(lines)


def find_matching_blueprint(
    document_bytes: bytes, content_type: str, category: str | None = None, ddb_key: str = ""
) -> PreclassificationMatchResult:
    """Match a document against available BDA blueprints.

    Called after preclassification to identify which specific blueprint the document
    matches. The matched category is stored in DDB and, when preclassification routing
    is enabled, drives which BDA project the document is sent to.

    Gated by the enable-preclassification-blueprint-matching SSM flag (default true).
    Returns an empty result when disabled.

    If category is provided, only blueprints in that category are considered.
    """
    from documentai_api.utils.ssm import is_preclassification_blueprint_matching_enabled

    if not is_preclassification_blueprint_matching_enabled():
        return PreclassificationMatchResult()

    from documentai_api.utils.schemas import get_all_schemas

    all_schemas = get_all_schemas()

    if category:
        filtered = {k: v for k, v in all_schemas.items() if v.category == category}
        schemas = filtered or all_schemas
    else:
        schemas = all_schemas

    if not schemas:
        logger.warning("No blueprint schemas available for matching")
        return PreclassificationMatchResult()

    # Blueprint matching only needs the first window: it identifies the form type,
    # not consistency across the full document. Intentionally different from preclassify_document.
    with tracer.start_as_current_span("pdf.truncate_for_blueprint"):
        document_bytes = _prepare_document_bytes(document_bytes, content_type)

    prompt = _build_blueprint_prompt(schemas)
    content_block = _build_content_block(document_bytes, content_type)

    messages = [
        {
            "role": "user",
            "content": [content_block, {"text": prompt}],
        }
    ]

    try:
        model_id = get_classification_model_id()
        start = time.time()

        with tracer.start_as_current_span("bedrock.blueprint_match") as span:
            span.set_attribute("bedrock.model_id", model_id)
            span.set_attribute("document.content_type", content_type)
            span.set_attribute("blueprint.schema_count", len(schemas))
            response = invoke_and_track(
                messages=messages,
                model_id=model_id,
                temperature=0.0,
                ddb_key=ddb_key,
                pipeline_step=PipelineStep.PRECLASSIFICATION,
                operation=PipelineOperation.BLUEPRINT_MATCH,
            )

        elapsed = round(time.time() - start, 2)
        text = response["output"]["message"]["content"][0]["text"]

        try:
            parsed = _BlueprintMatchResponse.model_validate_json(text)
        except ValidationError as e:
            logger.warning(f"Blueprint matching returned invalid output: {e}")
            return PreclassificationMatchResult(
                duration_seconds=Decimal(str(elapsed)),
            )

        matched = parsed.matched_blueprint

        if matched and matched == "OTHER":
            logger.info(f"Blueprint match: model returned OTHER (confidence {parsed.confidence})")
            matched = None
        elif matched and matched not in schemas:
            logger.warning(
                f"Blueprint match '{matched}' rejected: not an exact schema key "
                f"(confidence {parsed.confidence}); known keys: {sorted(schemas)}"
            )
            matched = None

        # Confidence threshold: reject weak matches
        if matched and parsed.confidence < 0.5:
            logger.info(
                f"Blueprint match '{matched}' rejected: confidence {parsed.confidence} below threshold"
            )
            matched = None

        matched_schema = schemas.get(matched) if matched else None

        return PreclassificationMatchResult(
            matched_document_type=matched,
            confidence=max(0.0, min(1.0, parsed.confidence)),
            category=matched_schema.category if matched_schema else None,
            duration_seconds=Decimal(str(elapsed)),
        )
    except Exception as e:
        logger.error(f"Blueprint matching error: {e}")
        return PreclassificationMatchResult()
