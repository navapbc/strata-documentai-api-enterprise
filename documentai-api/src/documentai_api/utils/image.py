"""Image utilities: PDF page rendering and pixel-level measurement."""

from __future__ import annotations

import numpy as np
import pypdfium2 as pdfium
from PIL import Image

from documentai_api.utils.geometry import BoundingBox

RENDER_DPI = 300
TRIM_FRACTION = 0.20  # trim from each edge before measuring


class PageCache:
    """Memoises render_page calls within a single extraction."""

    def __init__(self, file_bytes: bytes) -> None:
        self._file_bytes = file_bytes
        self._cache: dict[int, Image.Image] = {}

    def get(self, page: int) -> Image.Image:
        if page not in self._cache:
            self._cache[page] = render_page(self._file_bytes, page - 1)
        return self._cache[page]


def render_page(file_bytes: bytes, page_index: int) -> Image.Image:
    """Render a single PDF page to a grayscale PIL image."""
    pdf = pdfium.PdfDocument(file_bytes)
    page = pdf[page_index]
    scale = RENDER_DPI / 72.0
    bitmap = page.render(scale=scale, grayscale=True)
    return bitmap.to_pil()  # type: ignore[no-any-return]


def measure_bbox_density(img: Image.Image, bbox: BoundingBox) -> float:
    """Dark-pixel density (0-1) in the inner part of a bbox given as page fractions."""
    w, h = img.size
    x1 = int(bbox.Left * w)
    y1 = int(bbox.Top * h)
    x2 = int((bbox.Left + bbox.Width) * w)
    y2 = int((bbox.Top + bbox.Height) * h)

    bw = max(x2 - x1, 1)
    bh = max(y2 - y1, 1)
    trim_x = int(bw * TRIM_FRACTION)
    trim_y = int(bh * TRIM_FRACTION)

    inner = img.crop((x1 + trim_x, y1 + trim_y, x2 - trim_x, y2 - trim_y))
    arr = np.array(inner)
    return float((arr < 128).mean())
