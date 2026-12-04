"""Tests for radio_detection.get_checked and image.PageCache."""

from unittest.mock import MagicMock, patch

from documentai_api.utils.image import PageCache
from documentai_api.utils.radio_detection import DENSITY_THRESHOLD, MARK_CONTRAST, get_checked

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
