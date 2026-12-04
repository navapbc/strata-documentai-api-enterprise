"""Tests for radio_detection.get_checked and image.PageCache."""

import io
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from documentai_api.utils.image import RENDER_MAX_PX, PageCache, render_page
from documentai_api.utils.radio_detection import DENSITY_THRESHOLD, MARK_CONTRAST, get_checked
from tests.helpers.documents import generate_blank_pdf

# =============================================================================
# get_checked
# =============================================================================


def test_get_checked_single_above_threshold():
    value, ambiguous = get_checked([(DENSITY_THRESHOLD + 0.01, "yes")], [])
    assert value == "yes"
    assert not ambiguous


def test_get_checked_single_below_threshold():
    value, ambiguous = get_checked([(DENSITY_THRESHOLD - 0.01, "yes")], [])
    assert value is None
    assert not ambiguous


def test_get_checked_two_circles_one_darker():
    light = 0.10
    dark = light + MARK_CONTRAST + 0.01
    value, ambiguous = get_checked([(light, "no"), (dark, "yes")], [])
    assert value == "yes"
    assert not ambiguous


def test_get_checked_two_circles_equal_density():
    value, ambiguous = get_checked([(0.20, "yes"), (0.20, "no")], [])
    assert value is None
    assert not ambiguous


def test_get_checked_selected_wins_over_density_both_ambiguous():
    light = 0.10
    dark = light + MARK_CONTRAST + 0.01
    # Textract-selected "no" and density-marked "yes" both qualify - selected comes first so
    # "no" wins, but two candidates make it ambiguous.
    value, ambiguous = get_checked([(light, "no"), (dark, "yes")], ["no"])
    assert value == "no"  # selected comes first
    assert ambiguous


# =============================================================================
# PageCache
# =============================================================================


def test_page_cache_renders_once():
    fake_image = MagicMock()
    with patch("documentai_api.utils.image.render_page", return_value=fake_image) as mock_render:
        cache = PageCache(b"fakepdf")
        img1 = cache.get(1)
        img2 = cache.get(1)

    assert img1 is fake_image
    assert img2 is fake_image
    mock_render.assert_called_once_with(b"fakepdf", 0)


def _png_bytes(size: tuple[int, int] = (40, 30)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


def test_render_page_reads_an_image_upload_as_page_one():
    img = render_page(_png_bytes((40, 30)), 0)

    assert img.mode == "L"
    assert img.size == (40, 30)


def test_render_page_rejects_a_second_page_of_an_image():
    with pytest.raises(ValueError, match="one page"):
        render_page(_png_bytes(), 1)


def test_render_page_still_renders_pdfs():
    img = render_page(generate_blank_pdf(num_pages=2), 1)

    assert img.mode == "L"


def test_render_page_caps_the_long_side_of_a_huge_page():
    """A page thousands of points wide is rendered down instead of at 300 dpi."""
    buf = io.BytesIO()
    Image.new("RGB", (4000, 5000), "white").save(buf, format="PDF", resolution=72)

    img = render_page(buf.getvalue(), 0)

    assert max(img.size) == RENDER_MAX_PX


def test_render_page_keeps_300_dpi_for_a_letter_page():
    """Normal pages are unaffected by the cap: 8.5 x 11 in at 300 dpi."""
    img = render_page(generate_blank_pdf(num_pages=1, width=612, height=792), 0)

    # pdfium rounds the pixel size up by at most a pixel
    assert img.size[0] == pytest.approx(2550, abs=1)
    assert img.size[1] == pytest.approx(3300, abs=1)


def test_render_page_keeps_300_dpi_for_an_a4_page():
    img = render_page(generate_blank_pdf(num_pages=1, width=595, height=842), 0)

    assert img.size == (2480, 3509)
