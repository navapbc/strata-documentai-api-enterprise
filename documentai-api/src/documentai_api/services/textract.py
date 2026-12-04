"""Textract service: identity documents and async form analysis."""

from dataclasses import dataclass
from typing import Any

from documentai_api.logging import get_logger
from documentai_api.services.aws_client_factory import AWSClientFactory

logger = get_logger(__name__)


def analyze_id(image_bytes: bytes) -> dict[str, Any]:
    """Call Textract AnalyzeID for identity documents."""
    logger.info(f"Calling Textract AnalyzeID ({len(image_bytes)} bytes)")
    try:
        client = AWSClientFactory.get_textract_client()
        response: dict[str, Any] = client.analyze_id(DocumentPages=[{"Bytes": image_bytes}])
        doc_count = len(response.get("IdentityDocuments", []))
        logger.info(f"Textract AnalyzeID returned {doc_count} identity document(s)")
        return response
    except Exception as e:
        logger.error(f"Textract AnalyzeID failed: {e}")
        raise


@dataclass
class TextractWord:
    text: str
    confidence: float
    left: float
    top: float
    width: float
    height: float


@dataclass
class TextractLine:
    text: str


def _detect_document_text(image_bytes: bytes) -> list[dict[str, Any]]:
    """Call Textract DetectDocumentText and return the raw Blocks list."""
    client = AWSClientFactory.get_textract_client()
    response: dict[str, Any] = client.detect_document_text(Document={"Bytes": image_bytes})
    return list(response["Blocks"])


def get_words(image_bytes: bytes) -> list[TextractWord]:
    """Return WORD blocks from Textract DetectDocumentText."""
    words, _ = get_words_and_lines(image_bytes)
    return words


def get_words_and_lines(
    image_bytes: bytes,
) -> tuple[list[TextractWord], list[TextractLine]]:
    """Return WORD and LINE blocks from a single Textract DetectDocumentText call."""
    words: list[TextractWord] = []
    lines: list[TextractLine] = []
    for b in _detect_document_text(image_bytes):
        block_type = b["BlockType"]
        if block_type == "WORD":
            bb = b["Geometry"]["BoundingBox"]
            words.append(
                TextractWord(
                    text=b["Text"],
                    confidence=b["Confidence"],
                    left=bb["Left"],
                    top=bb["Top"],
                    width=bb["Width"],
                    height=bb["Height"],
                )
            )
        elif block_type == "LINE":
            lines.append(TextractLine(text=b["Text"]))
    return words, lines


def get_document_analysis_blocks(job_id: str) -> list[dict[str, Any]]:
    """Retrieve all Blocks from a completed Textract StartDocumentAnalysis job."""
    client = AWSClientFactory.get_textract_client()
    blocks: list[dict[str, Any]] = []
    next_token: str | None = None

    while True:
        kwargs: dict[str, Any] = {"JobId": job_id}

        if next_token:
            kwargs["NextToken"] = next_token

        response = client.get_document_analysis(**kwargs)
        blocks.extend(response.get("Blocks", []))
        next_token = response.get("NextToken")

        if not next_token:
            break

    logger.info(f"GetDocumentAnalysis JobId={job_id}: retrieved {len(blocks)} blocks")
    return blocks


def start_document_analysis(
    source_bucket: str,
    source_key: str,
    job_id: str,
    feature_types: list[str] | None = None,
) -> str:
    """Call Textract StartDocumentAnalysis async.

    feature_types defaults to ["FORMS", "TABLES"] when not supplied.
    job_id (the document UUID) is set as JobTag and echoed back in the SNS
    notification so the result processor can look up the DDB record.

    Returns the Textract JobId.
    """
    from documentai_api.config.env import get_env_config

    env = get_env_config()
    logger.info(f"Starting Textract StartDocumentAnalysis for s3://{source_bucket}/{source_key}")
    client = AWSClientFactory.get_textract_client()

    kwargs: dict[str, Any] = {
        "DocumentLocation": {"S3Object": {"Bucket": source_bucket, "Name": source_key}},
        "FeatureTypes": feature_types or ["FORMS", "TABLES"],
    }

    if env.textract_form_completion_topic_arn and env.textract_sns_role_arn:
        kwargs["NotificationChannel"] = {
            "SNSTopicArn": env.textract_form_completion_topic_arn,
            "RoleArn": env.textract_sns_role_arn,
        }

    if job_id:
        kwargs["JobTag"] = job_id

    response = client.start_document_analysis(**kwargs)
    textract_job_id: str = response["JobId"]
    logger.info(f"Textract StartDocumentAnalysis JobId: {textract_job_id}")
    return textract_job_id


def get_ocr_blocks(image_bytes: bytes) -> list[dict[str, Any]]:
    """Return all blocks from Textract DetectDocumentText (LINE, WORD, PAGE, etc.)."""
    return _detect_document_text(image_bytes)


def get_layout_ocr_blocks(image_bytes: bytes) -> list[dict[str, Any]]:
    """Return all blocks from Textract AnalyzeDocument with the LAYOUT feature.

    Includes the same LINE/WORD/PAGE blocks as DetectDocumentText, plus LAYOUT_*
    blocks (LAYOUT_TEXT, LAYOUT_TABLE, etc.) whose CHILD relationships reference
    LINE blocks in correct multi-column reading order. Used for the LLM
    extraction path only - DetectDocumentText's flat line order can interleave
    side-by-side columns (e.g. a letterhead address next to an employee info
    block), which confuses citation-based extraction.
    """
    client = AWSClientFactory.get_textract_client()
    response: dict[str, Any] = client.analyze_document(
        Document={"Bytes": image_bytes}, FeatureTypes=["LAYOUT"]
    )
    blocks: list[dict[str, Any]] = response["Blocks"]
    return blocks
