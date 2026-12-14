"""Document bounding-box detection via Bedrock vision models."""

import io
import re
import time
from dataclasses import dataclass, field
from decimal import Decimal

from PIL import Image

from documentai_api.constants.defaults import BedrockDefaults, PreprocessingBoundingBoxDefaults
from documentai_api.constants.processing import PipelineOperation, PipelineStep
from documentai_api.dtos.processing import CropResult
from documentai_api.logging import get_logger
from documentai_api.utils.bedrock_invoker import invoke_and_track
from documentai_api.utils.ssm import get_bounding_box_model_id

logger = get_logger(__name__)


@dataclass
class BboxResult:
    bbox: tuple[float, float, float, float] | None = None
    crop_result: CropResult = field(default_factory=CropResult)


def _parse_bbox(text: str) -> tuple[float, float, float, float] | None:
    """Extract a 4-number bounding box from the model's text response."""
    if re.search(r"bounding_box\"?\s*:\s*null", text):
        return None
    match = PreprocessingBoundingBoxDefaults.ARRAY_RE.search(text)
    if not match:
        return None
    return tuple(float(v) for v in match.groups())  # type: ignore[return-value]


def _downscale_for_detection(image_bytes: bytes, content_type: str) -> tuple[bytes, str]:
    """Return image bytes and format within Bedrock Converse per-image limits.

    Downscales an in-memory copy only for the detection call; the returned bbox
    is on a normalized 0-1000 scale so it applies to the full-resolution original.
    """
    fmt = content_type.split("/")[1]
    max_bytes = int(BedrockDefaults.BEDROCK_CONVERSE_MAX_IMAGE_BYTES)
    max_dim = int(BedrockDefaults.BEDROCK_CONVERSE_MAX_IMAGE_DIMENSION_PX)

    try:
        img = Image.open(io.BytesIO(image_bytes))
        if len(image_bytes) <= max_bytes and max(img.size) <= max_dim:
            return image_bytes, fmt

        img = img.convert("RGB")

        if max(img.size) > max_dim:
            scale = max_dim / max(img.size)
            img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))))

        downscaled = b""
        for quality in (85, 70, 55, 40):
            output = io.BytesIO()
            img.save(output, format="JPEG", quality=quality)
            downscaled = output.getvalue()
            if len(downscaled) <= max_bytes:
                break
        else:
            while len(downscaled) > max_bytes and min(img.size) > 2:
                img = img.resize((max(1, img.width // 2), max(1, img.height // 2)))
                output = io.BytesIO()
                img.save(output, format="JPEG", quality=40)
                downscaled = output.getvalue()

        logger.info(
            "Downscaled image for bbox detection",
            extra={"original_bytes": len(image_bytes), "detection_bytes": len(downscaled)},
        )
        return downscaled, "jpeg"
    except Exception as e:
        logger.warning(f"Could not downscale image for bbox detection: {e}")
        return image_bytes, fmt


def detect_document_bbox(image_bytes: bytes, content_type: str, ddb_key: str) -> BboxResult:
    """Detect the primary document's bounding box in an image via Bedrock vision model."""
    result = BboxResult()

    if not content_type.startswith("image/"):
        return result

    detection_bytes, detection_format = _downscale_for_detection(image_bytes, content_type)

    messages = [
        {
            "role": "user",
            "content": [
                {"image": {"format": detection_format, "source": {"bytes": detection_bytes}}},
                {"text": PreprocessingBoundingBoxDefaults.PROMPT},
            ],
        }
    ]

    try:
        model_id = get_bounding_box_model_id()
        start = time.time()
        response = invoke_and_track(
            model_id=model_id,
            messages=messages,
            ddb_key=ddb_key,
            pipeline_step=PipelineStep.EXTRACTION,
            operation=PipelineOperation.CROP,
        )
        elapsed = round(time.time() - start, 2)

        result.crop_result.duration_seconds = Decimal(str(elapsed))
        result.crop_result.model_id = model_id

        text = response["output"]["message"]["content"][0]["text"]
        box = _parse_bbox(text)

        if box is None:
            return result

        x1, y1, x2, y2 = box

        if not (0 <= x1 < x2 <= 1000 and 0 <= y1 < y2 <= 1000):
            logger.warning(f"Ignoring invalid document bbox: {box}")
            return result

        result.bbox = (x1, y1, x2, y2)
        return result
    except Exception as e:
        logger.warning(f"Document bbox detection failed: {e}")
        return result
