"""Radio circle and checkbox detection (numpy and Pillow only)."""

from __future__ import annotations

import numpy as np
from PIL import Image

from documentai_api.utils.geometry import BoundingBox, Rect
from documentai_api.utils.image import TRIM_FRACTION, measure_bbox_density

DENSITY_THRESHOLD = 0.15
MARK_CONTRAST = 0.07

_SEARCH_SPAN = 3.0  # how far from the text to look, in text heights
_SEARCH_WIDTH = 1.6  # half-width of the search band across the text, in text heights
_CIRCLE_DIAMETER_MIN = 0.9
_CIRCLE_DIAMETER_MAX = 2.4
_CIRCLE_ASPECT_MIN = 0.8
_CIRCLE_ASPECT_MAX = 1.25


def get_checked(
    densities: list[tuple[float, str]],
    selected: list[str],
    mark_contrast: float = MARK_CONTRAST,
) -> tuple[str | None, bool]:
    """Return (winning option value, ambiguous) from density readings and Textract fallbacks.

    `ambiguous` is True when more than one option appears checked.
    """
    if len(densities) > 1:
        lightest = min(d for d, _ in densities)
        marked = sorted((d for d in densities if d[0] - lightest >= mark_contrast), reverse=True)
    else:
        marked = [d for d in densities if d[0] > DENSITY_THRESHOLD]

    chosen = selected + [value for _, value in marked]
    if not chosen:
        return None, False
    return chosen[0], len(chosen) > 1


def _components(dark: np.ndarray) -> list[Rect]:
    """Bounding boxes of 8-connected dark blobs."""
    seen = np.zeros_like(dark, dtype=bool)
    rows, cols = dark.shape
    boxes: list[Rect] = []

    for start_y, start_x in zip(*np.nonzero(dark), strict=True):
        if seen[start_y, start_x]:
            continue
        seen[start_y, start_x] = True
        stack = [(start_y, start_x)]
        x1 = x2 = start_x
        y1 = y2 = start_y
        while stack:
            y, x = stack.pop()
            x1, x2, y1, y2 = min(x1, x), max(x2, x), min(y1, y), max(y2, y)
            for ny in range(max(y - 1, 0), min(y + 2, rows)):
                for nx in range(max(x - 1, 0), min(x + 2, cols)):
                    if dark[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
        boxes.append(Rect(x1, y1, x2 + 1, y2 + 1))

    return boxes


def _find_radio(img: Image.Image, word: BoundingBox, side: str) -> Rect | None:
    """Pixel bbox of the nearest radio circle beside `word`, or None."""
    width, height = img.size
    left, top = word.Left * width, word.Top * height
    right, bottom = left + word.Width * width, top + word.Height * height
    unit = max(bottom - top, 1.0)
    centre_x, centre_y = (left + right) / 2, (top + bottom) / 2
    span, half = _SEARCH_SPAN * unit, _SEARCH_WIDTH * unit

    band = {
        "before": (left - span, centre_y - half, left, centre_y + half),
        "after": (right, centre_y - half, right + span, centre_y + half),
        "above": (centre_x - half, top - span, centre_x + half, top),
        "below": (centre_x - half, bottom, centre_x + half, bottom + span),
    }[side]
    rx1, ry1, rx2, ry2 = (max(int(v), 0) for v in band)
    rx2, ry2 = min(rx2, width), min(ry2, height)
    if rx2 <= rx1 or ry2 <= ry1:
        return None

    region = np.array(img.crop((rx1, ry1, rx2, ry2)))
    candidates = []
    for r in _components(region < 128):
        w, h = r.x2 - r.x1, r.y2 - r.y1
        if not (_CIRCLE_DIAMETER_MIN * unit <= h <= _CIRCLE_DIAMETER_MAX * unit):
            continue
        if not (_CIRCLE_ASPECT_MIN <= w / h <= _CIRCLE_ASPECT_MAX):
            continue

        cx, cy = rx1 + (r.x1 + r.x2) / 2, ry1 + (r.y1 + r.y2) / 2
        distance = {
            "before": left - cx,
            "after": cx - right,
            "above": top - cy,
            "below": cy - bottom,
        }[side]
        candidates.append((distance, Rect(rx1 + r.x1, ry1 + r.y1, rx1 + r.x2, ry1 + r.y2)))

    return min(candidates, key=lambda c: abs(c[0]))[1] if candidates else None


def read_circle(img: Image.Image, word: BoundingBox, side: str) -> tuple[float, BoundingBox] | None:
    """(fill density 0-1, the circle's box) for the circle beside an option's text, or None.

    `word` is the text's bounding box as page fractions (Left, Top, Width, Height) and
    `side` is a spec `circle_position`: where the circle is relative to the text (before, after,
    above or below). The box is the whole circle as page fractions, outline included.
    """
    width, height = img.size
    circle = _find_radio(img, word, side)
    if circle is None:
        return None

    cw, ch = circle.x2 - circle.x1, circle.y2 - circle.y1
    trim_x, trim_y = int(cw * TRIM_FRACTION), int(ch * TRIM_FRACTION)
    inner_w = (cw - 2 * trim_x) / width
    inner_h = (ch - 2 * trim_y) / height

    if inner_w <= 0 or inner_h <= 0:
        return None

    inner = BoundingBox(
        Left=(circle.x1 + trim_x) / width,
        Top=(circle.y1 + trim_y) / height,
        Width=inner_w,
        Height=inner_h,
    )
    outer = BoundingBox(
        Left=circle.x1 / width, Top=circle.y1 / height, Width=cw / width, Height=ch / height
    )
    return measure_bbox_density(img, inner), outer


def circle_density(img: Image.Image, word: BoundingBox, side: str) -> float | None:
    """Fill density (0-1) of the radio circle beside an option's text, or None if there is none."""
    circle = read_circle(img, word, side)
    return circle[0] if circle else None
