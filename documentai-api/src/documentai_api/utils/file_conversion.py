"""File format conversion for images (HEIC, WebP, GIF, BMP, TIFF) and scanned PDFs."""

import io
from concurrent.futures import ThreadPoolExecutor
from functools import partial

import pypdfium2 as pdfium
from opentelemetry import trace
from PIL import Image

from documentai_api.constants.defaults import PreClassificationDefaults, SystemDefaults
from documentai_api.constants.processing import PipelineStep
from documentai_api.logging import get_logger
from documentai_api.utils.otel_context import submit_with_otel_context
from documentai_api.utils.pdf import _has_text_layer, embed_ocr_text
from documentai_api.utils.textract_invoker import invoke_words_and_lines_and_track

logger = get_logger(__name__)
tracer = trace.get_tracer(__name__)


def convert_image_to_png(file_bytes: bytes, content_type: str) -> bytes:
    """Convert HEIC/WebP/GIF/BMP/TIFF image bytes to PNG.

    For animated GIFs, extracts the first frame only.

    Raises:
        ValueError: If conversion fails.
    """
    try:
        if content_type in ("image/heic", "image/heif"):
            from pillow_heif import register_heif_opener

            register_heif_opener()

        img = Image.open(io.BytesIO(file_bytes))

        if content_type == "image/gif" and getattr(img, "is_animated", False):
            img.seek(0)

        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")

        output = io.BytesIO()
        img.save(output, format="PNG")
        result = output.getvalue()

        logger.info(
            f"Converted {content_type} to PNG",
            extra={"original_size": len(file_bytes), "converted_size": len(result)},
        )

        return result

    except Exception as e:
        raise ValueError(f"Image conversion failed for {content_type}: {e}") from e


def convert_file(file_bytes: bytes, content_type: str) -> tuple[bytes, str]:
    """Convert a file to a BDA-native format.

    Returns:
        Tuple of (converted_bytes, output_content_type).

    Raises:
        ValueError: If conversion fails or content type is not supported.
    """
    image_types = (
        "image/bmp",
        "image/heic",
        "image/heif",
        "image/webp",
        "image/gif",
        "image/tiff",
    )
    if content_type in image_types:
        return convert_image_to_png(file_bytes, content_type), "image/png"

    raise ValueError(f"No conversion available for {content_type}")


def _render_page_jpeg(page: pdfium.PdfPage, max_dimension_px: int) -> bytes:
    """Render a PDF page to a JPEG whose long side is *max_dimension_px*."""
    width, height = page.get_size()
    if max(width, height) == 0:
        raise ValueError("Page has zero size")

    image = page.render(scale=max_dimension_px / max(width, height)).to_pil().convert("RGB")
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def convert_scanned_pdf(pdf_bytes: bytes, ddb_key: str | None) -> bytes:
    """Embed an OCR text layer into a scanned PDF so pypdf can extract it.

    If the PDF already has an embedded text layer, returns the original bytes
    unchanged. Otherwise renders each page to a size-capped JPEG via pypdfium2, calls Textract
    DetectDocumentText on all pages in parallel, and embeds the resulting LINE
    text as invisible content streams. Capped at MAX_PAGES_PER_DOCUMENT pages.

    Each OCR'd page is billed and records its own preclassification cost on the document
    (ddb_key), so a page that fails is not billed. A PDF with a text layer is not OCR'd and
    costs nothing. ddb_key is None when there is no document record yet (build page uploads),
    which skips the cost.

    Falls back to the original bytes on any error.
    """
    with tracer.start_as_current_span("pdf.has_text_layer") as span:
        has_text = _has_text_layer(pdf_bytes)
        span.set_attribute("pdf.has_text_layer", has_text)
    if has_text:
        return pdf_bytes

    try:
        with tracer.start_as_current_span("pdf.render_pages_for_ocr") as span:
            doc = pdfium.PdfDocument(pdf_bytes)
            max_pages = int(SystemDefaults.MAX_PAGES_PER_DOCUMENT)
            page_count = min(len(doc), max_pages)
            max_px = PreClassificationDefaults.SCANNED_PDF_OCR_MAX_IMAGE_PX
            page_images = [_render_page_jpeg(doc[i], max_px) for i in range(page_count)]
            span.set_attribute("pdf.page_count", page_count)
            span.set_attribute("pdf.ocr_image_bytes", sum(len(img) for img in page_images))

        ocr_page = partial(
            invoke_words_and_lines_and_track,
            ddb_key=ddb_key,
            pipeline_step=PipelineStep.PRECLASSIFICATION,
        )
        with (
            tracer.start_as_current_span("textract.detect_document_text_pages"),
            ThreadPoolExecutor(max_workers=len(page_images)) as executor,
        ):
            futures = [submit_with_otel_context(executor, ocr_page, img) for img in page_images]

        lines_per_page = [[ln.text for ln in f.result()[1]] for f in futures]

        with tracer.start_as_current_span("pdf.embed_ocr_text"):
            result = embed_ocr_text(pdf_bytes, lines_per_page)
        
        logger.info(
            f"Embedded OCR text layer into scanned PDF: {len(pdf_bytes):,} -> {len(result):,} bytes, "
            f"{page_count} page(s)"
        )
        return result

    except Exception as e:
        logger.warning(f"convert_scanned_pdf failed, using original bytes: {e}")
        return pdf_bytes
