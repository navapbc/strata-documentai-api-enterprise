import pytest

from documentai_api.utils.acro import to_page_fractions

CROP = (0.0, 0.0, 600.0, 800.0)
RECT = (60.0, 640.0, 180.0, 720.0)  # 120 x 80, near the top-left of an upright page


def _fractions(rect, crop, rotation):
    result = to_page_fractions(rect, crop, rotation)
    assert result is not None
    return result


def test_upright_page_measures_from_the_top_left():
    left, top, width, height = _fractions(RECT, CROP, 0)
    assert (left, top, width, height) == pytest.approx((0.1, 0.1, 0.2, 0.1))


def test_rotation_turns_the_page_clockwise():
    # a quarter turn puts the old top edge on the right: the box ends up top-right
    left, top, width, height = _fractions(RECT, CROP, 90)
    assert (left, top, width, height) == pytest.approx((640 / 800, 60 / 600, 80 / 800, 120 / 600))
    left, top, width, height = _fractions(RECT, CROP, 180)
    assert (left, top, width, height) == pytest.approx((420 / 600, 640 / 800, 0.2, 0.1))
    left, top, width, height = _fractions(RECT, CROP, 270)
    assert (left, top, width, height) == pytest.approx((80 / 800, 420 / 600, 80 / 800, 120 / 600))


def test_crop_box_offset_is_removed():
    left, top, _, _ = _fractions((70.0, 650.0, 190.0, 730.0), (10.0, 10.0, 610.0, 810.0), 0)
    assert (left, top) == pytest.approx((0.1, 0.1))


def test_empty_crop_box_has_no_fractions():
    assert to_page_fractions(RECT, (0.0, 0.0, 0.0, 800.0), 0) is None
