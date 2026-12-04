"""Image utilities: PDF page rendering and pixel-level measurement."""

from __future__ import annotations

import io

import numpy as np
import pypdfium2 as pdfium
from opentelemetry import trace
from PIL import Image, ImageOps

from documentai_api.constants.file_validation import FileValidation
from documentai_api.utils.geometry import BoundingBox

tracer = trace.get_tracer(__name__)

RENDER_DPI = 300
# Long-side cap in pixels. 300 dpi is the target, but a phone-photo page is thousands of points
# wide and renders to ~75 MP. 3600 px covers 300 dpi on letter, A4 and nearly legal, so normal
# forms render as before. Circle reading uses page fractions, so it does not depend on the size.
RENDER_MAX_PX = 3600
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
    """Render a single PDF page, or read an image upload as page 1, to a grayscale PIL image."""
    with tracer.start_as_current_span("image.render_page") as span:
        span.set_attribute("image.page_index", page_index)
        if not FileValidation.is_pdf(file_bytes):
            if page_index != 0:
                raise ValueError(f"An image has one page, got page index {page_index}")
            image = ImageOps.exif_transpose(Image.open(io.BytesIO(file_bytes))).convert("L")
        else:
            pdf = pdfium.PdfDocument(file_bytes)
            page = pdf[page_index]
            width, height = page.get_size()
            scale = min(RENDER_DPI / 72.0, RENDER_MAX_PX / max(width, height, 1.0))
            bitmap = page.render(scale=scale, grayscale=True)
            image = bitmap.to_pil()

        span.set_attribute("image.width_px", image.size[0])
        span.set_attribute("image.height_px", image.size[1])
        return image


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
