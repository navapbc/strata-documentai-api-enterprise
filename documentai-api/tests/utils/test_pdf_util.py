"""Tests for utils/pdf.py."""

import io
from unittest.mock import patch

from pypdf import PdfReader

from documentai_api.utils.pdf import (
    _has_text_layer,
    chunk_pdf,
    compress_pdf_for_classification,
    embed_ocr_text,
    truncate_pdf_to_pages,
)
from tests.helpers.documents import (
    generate_blank_pdf,
    generate_blank_pdf_image,
    generate_image_pdf_with_text,
)

MAX_PX = 200  # small limit so tests don't need huge images


# --- compress_pdf_for_classification ---


def test_compress_oversized_scan_reduces_size_and_preserves_page_count():
    pdf = generate_blank_pdf_image(num_pages=2, width=2000, height=2000)
    result = compress_pdf_for_classification(pdf, MAX_PX)
    assert len(result) < len(pdf)
    assert len(PdfReader(io.BytesIO(result)).pages) == 2


def test_compress_oversized_page_reduces_size_and_preserves_page_count():
    # pypdfium2 flattens to bitmap; text layer is not preserved
    pdf = generate_image_pdf_with_text("HELLO_MARKER", width=2000, height=2000)
    result = compress_pdf_for_classification(pdf, MAX_PX)
    assert len(result) < len(pdf)
    assert len(PdfReader(io.BytesIO(result)).pages) == 1


def test_compress_digital_pdf_returns_original_object():
    # Blank PDF has no images: pre-scan returns original
    pdf = generate_blank_pdf(num_pages=2)
    result = compress_pdf_for_classification(pdf, MAX_PX)
    assert result is pdf


def test_compress_small_scan_returns_original_object():
    # Images already within limit: any_compressed stays False
    pdf = generate_blank_pdf_image(num_pages=1, width=100, height=100)
    result = compress_pdf_for_classification(pdf, MAX_PX)
    assert result is pdf


def test_compress_malformed_pdf_returns_original_object():
    not_a_pdf = b"%PDF-1.4 not a real pdf"
    result = compress_pdf_for_classification(not_a_pdf, MAX_PX)
    assert result is not_a_pdf


def test_compress_non_pdf_bytes_returns_original_object():
    jpeg = b"\xff\xd8\xff" + b"\x00" * 100
    result = compress_pdf_for_classification(jpeg, MAX_PX)
    assert result is jpeg


def test_compress_size_guard_returns_original_when_flatten_is_larger():
    # If flatten produces a larger file, return the original bytes unchanged
    pdf = generate_blank_pdf_image(num_pages=1, width=201, height=201)
    bloated = pdf + b"\x00" * 100_000
    with patch("documentai_api.utils.pdf._flatten_pdf_with_pdfium", return_value=bloated):
        result = compress_pdf_for_classification(pdf, MAX_PX)
    assert result is pdf


# --- truncate_pdf_to_pages ---


def test_truncate_returns_original_when_under_limit():
    pdf = generate_blank_pdf(num_pages=3)
    result = truncate_pdf_to_pages(pdf, 5)
    assert result is pdf


def test_truncate_cuts_to_max_pages():
    pdf = generate_blank_pdf(num_pages=8)
    result = truncate_pdf_to_pages(pdf, 5)
    assert len(PdfReader(io.BytesIO(result)).pages) == 5


def test_truncate_returns_original_on_malformed_pdf():
    bad_pdf = b"%PDF-1.4 this is not a real pdf"
    result = truncate_pdf_to_pages(bad_pdf, 5)
    assert result is bad_pdf


# --- chunk_pdf ---


def test_chunk_pdf_splits_into_disjoint_windows():
    chunks = chunk_pdf(generate_blank_pdf(num_pages=7), 3)
    assert [len(PdfReader(io.BytesIO(c)).pages) for c in chunks] == [3, 3, 1]


def test_chunk_pdf_at_or_below_window_size_returns_original():
    pdf = generate_blank_pdf(num_pages=3)
    assert chunk_pdf(pdf, 3) == [pdf]


# --- _has_text_layer ---


def test_has_text_layer_returns_false_for_image_only_pdf():
    pdf = generate_blank_pdf_image(num_pages=1)
    assert _has_text_layer(pdf) is False


def test_has_text_layer_returns_true_for_pdf_with_text():
    pdf = generate_image_pdf_with_text("HELLO")
    assert _has_text_layer(pdf) is True


def test_has_text_layer_returns_false_for_blank_pdf():
    pdf = generate_blank_pdf(num_pages=1)
    assert _has_text_layer(pdf) is False


# --- embed_ocr_text ---


def test_embed_ocr_text_lines_are_individually_extractable():
    """Each embedded line must round-trip through pypdf.extract_text() as a separate line.

    This is the core invariant: try_text_match_standard_form builds doc_lines from
    splitlines(), so a phrase that is a single Textract LINE must appear as its own
    entry in that set.

    Comparison is done after _normalize (which maps curly quotes to ASCII) because
    pypdf re-encodes some characters via the Helvetica font metrics on extraction.
    """
    from documentai_api.utils.preclassification import _normalize

    pdf = generate_blank_pdf_image(num_pages=1)
    lines = [
        "Form WH-380-E, Revised June 2020 Page 1 of 4",
        "SECTION II - HEALTH CARE PROVIDER",
        "PART C: Essential Job Functions",
    ]
    result = embed_ocr_text(pdf, [lines])

    reader = PdfReader(io.BytesIO(result))
    extracted = reader.pages[0].extract_text() or ""
    extracted_lines = {_normalize(ln.strip()) for ln in extracted.splitlines() if ln.strip()}

    for line in lines:
        assert _normalize(line) in extracted_lines, f"Line not found after round-trip: {line!r}"


def test_embed_ocr_text_skips_pages_beyond_lines_list():
    pdf = generate_blank_pdf(num_pages=3)
    result = embed_ocr_text(pdf, [["only page 1"]])
    reader = PdfReader(io.BytesIO(result))
    assert (reader.pages[1].extract_text() or "").strip() == ""
    assert (reader.pages[2].extract_text() or "").strip() == ""


def test_embed_ocr_text_skips_empty_line_lists():
    pdf = generate_blank_pdf(num_pages=2)
    result = embed_ocr_text(pdf, [[], ["page 2 line"]])
    reader = PdfReader(io.BytesIO(result))
    assert (reader.pages[0].extract_text() or "").strip() == ""
    assert "page 2 line" in (reader.pages[1].extract_text() or "")


def test_embed_ocr_text_escapes_parentheses():
    pdf = generate_blank_pdf_image(num_pages=1)
    line = "Employer(s) Name"
    result = embed_ocr_text(pdf, [[line]])
    extracted = PdfReader(io.BytesIO(result)).pages[0].extract_text() or ""
    assert "Employer(s) Name" in extracted


def test_embed_ocr_text_preserves_page_count():
    pdf = generate_blank_pdf(num_pages=4)
    result = embed_ocr_text(pdf, [["line"] for _ in range(4)])
    assert len(PdfReader(io.BytesIO(result)).pages) == 4
