"""Tests for file conversion utility."""

import io
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image
from pypdf import PdfReader

from documentai_api.constants.defaults import PreClassificationDefaults
from documentai_api.utils.file_conversion import (
    convert_file,
    convert_image_to_png,
    convert_scanned_pdf,
)
from documentai_api.utils.preclassification import _normalize
from tests.helpers.documents import (
    generate_blank_pdf_image,
    generate_image_pdf_with_text,
)


def _create_test_image(format: str, mode: str = "RGB", animated: bool = False) -> bytes:
    """Create a test image in the given format."""
    output = io.BytesIO()
    img = Image.new(mode, (100, 100), color="red")

    if animated and format == "GIF":
        frame2 = Image.new(mode, (100, 100), color="blue")
        img.save(output, format=format, save_all=True, append_images=[frame2])
    else:
        img.save(output, format=format)

    return output.getvalue()


def test_convert_webp_to_png():
    """Test WebP to PNG conversion."""
    webp_bytes = _create_test_image("WEBP")
    result = convert_image_to_png(webp_bytes, "image/webp")

    img = Image.open(io.BytesIO(result))
    assert img.format == "PNG"


def test_convert_gif_to_png():
    """Test static GIF to PNG conversion."""
    gif_bytes = _create_test_image("GIF", mode="P")
    result = convert_image_to_png(gif_bytes, "image/gif")

    img = Image.open(io.BytesIO(result))
    assert img.format == "PNG"


def test_convert_animated_gif_takes_first_frame():
    """Test animated GIF takes first frame only."""
    gif_bytes = _create_test_image("GIF", mode="P", animated=True)
    result = convert_image_to_png(gif_bytes, "image/gif")

    img = Image.open(io.BytesIO(result))
    assert img.format == "PNG"
    assert not getattr(img, "is_animated", False)


def test_convert_rgba_to_png():
    """Test RGBA image converts properly."""
    rgba_bytes = _create_test_image("WEBP", mode="RGBA")
    result = convert_image_to_png(rgba_bytes, "image/webp")

    img = Image.open(io.BytesIO(result))
    assert img.format == "PNG"


def test_convert_invalid_bytes_raises():
    """Test invalid image bytes raises ValueError."""
    with pytest.raises(ValueError, match="Image conversion failed"):
        convert_image_to_png(b"not an image", "image/webp")


def test_convert_file_image_returns_png():
    """Test convert_file returns PNG bytes and correct content type for images."""
    webp_bytes = _create_test_image("WEBP")
    result_bytes, result_type = convert_file(webp_bytes, "image/webp")

    assert result_type == "image/png"
    img = Image.open(io.BytesIO(result_bytes))
    assert img.format == "PNG"


def test_convert_file_unsupported_raises():
    """Test convert_file raises ValueError for unsupported types."""
    with pytest.raises(ValueError, match="No conversion available"):
        convert_file(b"data", "application/pdf")


# --- convert_scanned_pdf ---

_FAKE_LINES = [
    "Form WH-380-E, Revised June 2020 Page 1 of 4",
    "SECTION II - HEALTH CARE PROVIDER",
]


def _make_textract_line(text: str) -> str:
    line = MagicMock()
    line.text = text
    return line


def test_convert_scanned_pdf_returns_original_when_text_layer_present():
    """PDFs that already have a text layer are returned unchanged."""
    pdf = generate_image_pdf_with_text("existing text")
    result = convert_scanned_pdf(pdf, None)
    assert result is pdf


def test_convert_scanned_pdf_embeds_lines_from_textract():
    """Lines returned by Textract are embedded and round-trip through pypdf."""
    pdf = generate_blank_pdf_image(num_pages=1)
    fake_lines = [_make_textract_line(t) for t in _FAKE_LINES]

    with patch(
        "documentai_api.utils.textract_invoker.get_words_and_lines",
        return_value=([], fake_lines),
    ):
        result = convert_scanned_pdf(pdf, None)

    assert result is not pdf
    extracted = PdfReader(io.BytesIO(result)).pages[0].extract_text() or ""
    extracted_lines = {_normalize(ln.strip()) for ln in extracted.splitlines() if ln.strip()}
    for line in _FAKE_LINES:
        assert _normalize(line) in extracted_lines, (
            f"Line not found after convert_scanned_pdf: {line!r}"
        )


def test_convert_scanned_pdf_falls_back_on_textract_error():
    """A Textract failure returns the original bytes with no exception raised."""
    pdf = generate_blank_pdf_image(num_pages=1)

    with patch(
        "documentai_api.utils.textract_invoker.get_words_and_lines",
        side_effect=RuntimeError("throttled"),
    ):
        result = convert_scanned_pdf(pdf, None)

    assert result is pdf


def test_convert_scanned_pdf_sends_size_capped_jpegs_to_textract():
    """A huge page is rendered down to the OCR size cap instead of a fixed scale."""
    page = Image.new("RGB", (4000, 5000), "white")
    buf = io.BytesIO()
    page.save(buf, format="PDF", resolution=72)  # a 4000 x 5000 pt page
    sent: list[bytes] = []

    def _fake_ocr(image_bytes: bytes) -> tuple[list[object], list[object]]:
        sent.append(image_bytes)
        return [], [_make_textract_line("SECTION II - HEALTH CARE PROVIDER")]

    with patch("documentai_api.utils.textract_invoker.get_words_and_lines", side_effect=_fake_ocr):
        convert_scanned_pdf(buf.getvalue(), None)

    assert len(sent) == 1
    sent_image = Image.open(io.BytesIO(sent[0]))
    assert sent_image.format == "JPEG"
    assert max(sent_image.size) == PreClassificationDefaults.SCANNED_PDF_OCR_MAX_IMAGE_PX
    assert len(sent[0]) < 1_000_000


# --- convert_scanned_pdf cost tracking ---

_WRITE = "documentai_api.utils.service_cost.write_service_cost"
_OCR = "documentai_api.utils.textract_invoker.get_words_and_lines"


def test_convert_scanned_pdf_records_ocr_cost_per_page():
    pdf = generate_blank_pdf_image(num_pages=3)

    with patch(_OCR, return_value=([], [_make_textract_line("x")])), patch(_WRITE) as write:
        convert_scanned_pdf(pdf, "doc.pdf")

    assert write.call_count == 3  # each page records its own call
    for call in write.call_args_list:
        ddb_key, cost_key, pages = call.args
        assert ddb_key == "doc.pdf"
        assert str(cost_key) == "textract#preclassification#detectDocumentText#pages"
        assert pages == 1


def test_convert_scanned_pdf_records_no_cost_when_text_layer_present():
    pdf = generate_image_pdf_with_text("existing text")

    with patch(_OCR) as ocr, patch(_WRITE) as write:
        convert_scanned_pdf(pdf, "doc.pdf")

    ocr.assert_not_called()
    write.assert_not_called()


def test_convert_scanned_pdf_records_no_cost_when_ddb_key_is_none():
    """Build page uploads have no document record yet, so nothing is recorded."""
    pdf = generate_blank_pdf_image(num_pages=1)

    with patch(_OCR, return_value=([], [_make_textract_line("x")])), patch(_WRITE) as write:
        convert_scanned_pdf(pdf, None)

    write.assert_not_called()


def test_convert_scanned_pdf_bills_only_the_pages_that_succeeded():
    """One failed page falls the conversion back to the original, but the others were billed."""
    pdf = generate_blank_pdf_image(num_pages=3)
    results = [([], [_make_textract_line("x")]), RuntimeError("throttled"), ([], [])]

    with patch(_OCR, side_effect=results), patch(_WRITE) as write:
        assert convert_scanned_pdf(pdf, "doc.pdf") is pdf

    assert write.call_count == 2
