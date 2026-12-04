"""Tests for try_text_match_standard_form.

All tests use real fixture files or synthetic PDFs - no network calls.
"""

import io

import pytest
from pypdf import PdfReader, PdfWriter

from documentai_api.services.textract import TextractLine
from documentai_api.utils.preclassification import try_text_match_standard_form
from tests.helpers.documents import generate_blank_pdf
from tests.helpers.fixtures.paths import (
    TEST_DOCS_DIR_HAPPY_PATH,
    WH_380_E_6_2020_FULL_FILLABLE,
    WH_380_E_6_2020_FULL_FLAT,
    WH_380_F_6_2020_FULL_FILLABLE,
    WH_380_F_6_2020_FULL_FLAT_IMAGE_ONLY,
    WH_380_F_6_2020_FULL_FLAT_IMAGE_ONLY_PAGE1,
    WH_380_F_6_2020_SPARSE_FILLABLE,
)


def _make_lines(*texts: str) -> list[TextractLine]:
    return [TextractLine(text=t) for t in texts]


# =============================================================================
# Digital PDF path
# =============================================================================


@pytest.mark.parametrize(
    ("path", "expected_form_id", "expected_document_type"),
    [
        (WH_380_E_6_2020_FULL_FILLABLE, "wh-380-e", "wh-380-e-6-2020"),
        (WH_380_E_6_2020_FULL_FLAT, "wh-380-e", "wh-380-e-6-2020"),
        (WH_380_F_6_2020_FULL_FILLABLE, "wh-380-f", "wh-380-f-6-2020"),
        (WH_380_F_6_2020_SPARSE_FILLABLE, "wh-380-f", "wh-380-f-6-2020"),
    ],
)
def test_text_match_hits_on_standard_form_pdfs(path, expected_form_id, expected_document_type):
    """Digital standard form PDFs match via embedded text without any network call."""
    result = try_text_match_standard_form(path.read_bytes(), "application/pdf")

    assert result is not None
    assert result.matched_document_type == expected_document_type
    assert result.category == expected_form_id
    assert result.confidence == 1.0
    assert result.missing_pages == []


@pytest.mark.parametrize(
    "path",
    [
        TEST_DOCS_DIR_HAPPY_PATH / "synthetic-assets-bank-statement-render.pdf",
        TEST_DOCS_DIR_HAPPY_PATH / "synthetic-expense-child-support-rendered.pdf",
    ],
)
def test_text_match_returns_none_for_image_based_pdfs(path):
    """Image-only PDFs have no embedded text, so the fast path returns None."""
    result = try_text_match_standard_form(path.read_bytes(), "application/pdf")

    assert result is None


@pytest.mark.parametrize(
    "path",
    [
        TEST_DOCS_DIR_HAPPY_PATH / "synthetic-assets-bank-statement-scan.jpg",
        TEST_DOCS_DIR_HAPPY_PATH / "synthetic-tax-w2-wage-statement.png",
    ],
)
def test_text_match_returns_none_for_images(path):
    """Non-PDF content types are skipped immediately."""
    suffix = path.suffix.lower()
    content_type = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png"}[
        suffix.lstrip(".")
    ]

    result = try_text_match_standard_form(path.read_bytes(), content_type)

    assert result is None


def test_text_match_image_only_form_pdf_returns_none_without_ocr():
    """A real form rendered to page images has no text layer, so only OCR lines can match it."""
    result = try_text_match_standard_form(
        WH_380_F_6_2020_FULL_FLAT_IMAGE_ONLY.read_bytes(), "application/pdf"
    )

    assert result is None


def test_text_match_form_png_returns_none_without_ocr():
    """A form uploaded as an image matches only when the caller supplies OCR lines."""
    result = try_text_match_standard_form(
        WH_380_F_6_2020_FULL_FLAT_IMAGE_ONLY_PAGE1.read_bytes(), "image/png"
    )

    assert result is None


def test_text_match_partial_form_returns_missing_pages():
    """A single-page upload of a multi-page form matches but reports the missing pages."""
    full_pdf = WH_380_E_6_2020_FULL_FILLABLE.read_bytes()
    reader = PdfReader(io.BytesIO(full_pdf))
    writer = PdfWriter()
    writer.add_page(reader.pages[0])
    buf = io.BytesIO()
    writer.write(buf)
    page_1_only = buf.getvalue()

    result = try_text_match_standard_form(page_1_only, "application/pdf")

    assert result is not None
    assert result.matched_document_type == "wh-380-e-6-2020"
    assert result.category == "wh-380-e"
    assert 4 in result.missing_pages
    assert 1 not in result.missing_pages


# =============================================================================
# OCR fallback path (scanned images)
# =============================================================================


def test_text_match_ocr_fallback_matches_standard_form():
    """When pypdf finds no text, ocr_lines from LINE blocks match multi-word phrases."""
    # Textract returns the footer as two lines and prints the section headers as written
    ocr_lines = _make_lines(
        "Form WH-380-E, Revised June 2020",
        "Page 1 of 4",
        "Employee's Serious Health Condition",
        "SECTION I - EMPLOYER",
        "SECTION II - HEALTH CARE PROVIDER",
        "PART C: Essential Job Functions",
        "Some other line on the page",
    )
    blank_pdf = generate_blank_pdf(num_pages=1)

    result = try_text_match_standard_form(blank_pdf, "application/pdf", ocr_lines=ocr_lines)

    assert result is not None
    assert result.matched_document_type == "wh-380-e-6-2020"
    assert result.category == "wh-380-e"
    assert result.confidence == 1.0
    assert result.missing_pages == []


def test_text_match_ocr_fallback_no_match_returns_none():
    """ocr_lines that don't contain any form's key phrases return None."""
    ocr_lines = _make_lines(
        "Invoice #12345",
        "Total Due: $500.00",
        "Thank you for your business",
    )
    blank_pdf = generate_blank_pdf(num_pages=1)

    result = try_text_match_standard_form(blank_pdf, "application/pdf", ocr_lines=ocr_lines)

    assert result is None


def test_text_match_ocr_fallback_none_and_no_pdf_text_returns_none():
    """No embedded text and no ocr_lines -> None."""
    blank_pdf = generate_blank_pdf(num_pages=1)

    result = try_text_match_standard_form(blank_pdf, "application/pdf", ocr_lines=None)

    assert result is None
