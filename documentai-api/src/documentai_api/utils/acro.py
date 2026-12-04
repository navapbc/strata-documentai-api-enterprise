"""Low-level AcroForm field readers (pypdf only, no form mapping)."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from pypdf import PdfReader

from documentai_api.logging import get_logger

logger = get_logger(__name__)

# PDF AcroForm / widget annotation keys
_FIELD_TYPE = "/FT"
_FIELD_FLAGS = "/Ff"
_PARTIAL_NAME = "/T"
_PARENT = "/Parent"
_RECT = "/Rect"
_SUBTYPE = "/Subtype"
_APPEARANCE = "/AP"
_APPEARANCE_NORMAL = "/N"
_ANNOTS = "/Annots"
_TOOLTIP = "/TU"

# /FT values
_FT_BUTTON = "/Btn"

# /Subtype value
_SUBTYPE_WIDGET = "/Widget"

# /Ff bit flag
_FF_RADIO = 1 << 15


class WidgetKind(StrEnum):
    TEXT = "text"
    CHECKBOX = "checkbox"
    RADIO_GROUP = "radio_group"


@dataclass
class _Widget:
    full_name: str
    rect: tuple[float, float, float, float]
    on_state: str | None
    is_radio_kid: bool
    is_checkbox: bool
    tooltip: str = ""


@dataclass
class AcroItem:
    """One AcroForm widget or radio group, with proximity-derived label."""

    kind: WidgetKind
    full_name: str
    page: int
    label: str
    rect: tuple[float, float, float, float] | None = None
    on_state: str | None = None  # checkbox only
    tooltip: str = ""  # the field's /TU entry, often the best label the PDF carries
    kids: list[tuple[str, tuple[float, float, float, float], str]] = field(
        default_factory=list
    )  # (on_state, rect, option_label)


@dataclass
class WidgetBox:
    """Where one form widget sits on its page, as fractions of the displayed page."""

    page: int  # 1-based
    left: float
    top: float
    width: float
    height: float
    states: tuple[str, ...] = ()  # appearance names of its "on" states, without the slash


def to_page_fractions(
    rect: tuple[float, float, float, float],
    crop: tuple[float, float, float, float],
    rotation: int,
) -> tuple[float, float, float, float] | None:
    """Convert a PDF rectangle to (left, top, width, height) fractions of the displayed page.

    `rect` and `crop` are (x0, y0, x1, y1) in PDF points with a bottom-left origin; `rotation` is
    the page's /Rotate. The displayed page is the crop box turned clockwise by `rotation`, and the
    result has a top-left origin like the page images the other extractors read. None if the crop
    box is empty.
    """
    cx0, cy0, cx1, cy1 = crop
    width, height = cx1 - cx0, cy1 - cy0
    if width <= 0 or height <= 0:
        return None

    turns = (rotation // 90) % 4
    xs = sorted((rect[0] - cx0, rect[2] - cx0))
    ys = sorted((rect[1] - cy0, rect[3] - cy0))
    # (u, v) is a point's offset from the crop box's bottom-left corner
    corners = [(u, v) for u in xs for v in ys]
    if turns == 0:
        shown, page_w, page_h = [(u, height - v) for u, v in corners], width, height
    elif turns == 1:
        shown, page_w, page_h = [(v, u) for u, v in corners], height, width
    elif turns == 2:
        shown, page_w, page_h = [(width - u, v) for u, v in corners], width, height
    else:
        shown, page_w, page_h = [(height - v, width - u) for u, v in corners], height, width

    left = min(x for x, _ in shown)
    top = min(y for _, y in shown)
    right = max(x for x, _ in shown)
    bottom = max(y for _, y in shown)
    return left / page_w, top / page_h, (right - left) / page_w, (bottom - top) / page_h


def read_widget_boxes(file_bytes: bytes) -> dict[str, list[WidgetBox]]:
    """Return {field name: its widgets' boxes}, in page order, for a fillable PDF.

    A radio group is listed under its own name and its options each carry their on-state, so the
    box of the selected option can be picked by its state. Empty when the PDF cannot be read.
    """
    try:
        reader = PdfReader(io.BytesIO(file_bytes))
        boxes: dict[str, list[WidgetBox]] = {}
        for page_idx, page in enumerate(reader.pages):
            crop_box = page.cropbox
            crop = (
                float(crop_box.left),
                float(crop_box.bottom),
                float(crop_box.right),
                float(crop_box.top),
            )
            rotation = int(page.rotation) % 360
            for annot in page.get(_ANNOTS, []):
                obj = annot.get_object()
                if obj.get(_SUBTYPE) != _SUBTYPE_WIDGET or obj.get(_RECT) is None:
                    continue

                fractions = to_page_fractions(
                    tuple(float(v) for v in obj[_RECT]),  # type: ignore[arg-type]
                    crop,
                    rotation,
                )
                if fractions is None:
                    continue

                appearance = obj.get(_APPEARANCE)
                normal = appearance.get(_APPEARANCE_NORMAL) if appearance is not None else None
                states = (
                    tuple(str(k).lstrip("/") for k in normal.keys() if str(k) != "/Off")  # noqa: SIM118
                    if normal is not None and hasattr(normal, "keys")
                    else ()
                )
                box = WidgetBox(page_idx + 1, *fractions, states=states)
                names = {_full_name(obj)}
                parent = obj.get(_PARENT)
                if parent is not None and obj.get(_PARTIAL_NAME):
                    # a radio option has its own name under the group's
                    names.add(_full_name(parent.get_object()))
                for name in names:
                    if name:
                        boxes.setdefault(name, []).append(box)
        return boxes
    except Exception as e:
        logger.warning(f"Could not read form widget positions: {e}")
        return {}


def read_acroform_fields(file_bytes: bytes) -> dict[str, Any] | None:
    """Return AcroForm fields from a PDF as {name: field_object}, or None if absent."""
    try:
        reader = PdfReader(io.BytesIO(file_bytes))
        fields = reader.get_fields()
        return fields or None
    except Exception as e:
        logger.debug(f"pypdf AcroForm read failed: {e}")
        return None


def _full_name(obj: Any) -> str:
    """Walk the /Parent chain to build the full dot-separated field name."""
    parts: list[str] = []
    node = obj

    while node:
        t = node.get(_PARTIAL_NAME)
        if t:
            parts.append(str(t))
        node = node.get(_PARENT)
        if node:
            node = node.get_object()

    return ".".join(reversed(parts))


def _page_text_lines(pdf_path: Path, page_idx: int) -> list[tuple[str, float, float, float, float]]:
    """Return (text, x0, y0, x1, y1) for text runs on the page (PDF points, top-left origin).

    Characters are grouped into runs: a new run starts when the gap to the previous
    character exceeds one em, or the y-band changes. This avoids the interleaved-glyph
    junk produced by reading one character at a time from PDFs with non-sequential glyph order.
    """
    doc = pdfium.PdfDocument(str(pdf_path))
    page = doc[page_idx]
    height = page.get_height()
    textpage = page.get_textpage()

    # Collect raw chars in PDF glyph order
    chars: list[tuple[str, float, float, float, float]] = []
    for i in range(textpage.count_chars()):
        ch = textpage.get_charbox(i, loose=False)
        if ch is None:
            continue
        x0, y0, x1, y1 = ch
        chars.append((textpage.get_text_range(i, 1), x0, height - y1, x1, height - y0))

    if not chars:
        return []

    # Sort into reading order: top-to-bottom, left-to-right
    chars.sort(key=lambda c: (round(c[2] / 4) * 4, c[1]))

    # Group into runs by proximity
    runs: list[tuple[str, float, float, float, float]] = []
    run_chars = [chars[0]]
    for ch in chars[1:]:
        prev = run_chars[-1]
        em = max(prev[3] - prev[2], ch[3] - ch[2], 1.0)
        same_band = abs(ch[2] - prev[2]) < em * 0.8
        close_x = ch[1] - prev[3] < em * 1.5
        if same_band and close_x:
            run_chars.append(ch)
        else:
            text = "".join(c[0] for c in run_chars)
            x0 = min(c[1] for c in run_chars)
            y0 = min(c[2] for c in run_chars)
            x1 = max(c[3] for c in run_chars)
            y1 = max(c[4] for c in run_chars)
            runs.append((text, x0, y0, x1, y1))
            run_chars = [ch]
    text = "".join(c[0] for c in run_chars)
    x0 = min(c[1] for c in run_chars)
    y0 = min(c[2] for c in run_chars)
    x1 = max(c[3] for c in run_chars)
    y1 = max(c[4] for c in run_chars)
    runs.append((text, x0, y0, x1, y1))

    return runs


def _nearest_text(
    rect: tuple[float, float, float, float],
    lines: list[tuple[str, float, float, float, float]],
    prefer: str = "right",
) -> str:
    """Find the nearest printed text to a widget rect.

    prefer='right'  - checkboxes and radio kids
    prefer='left'   - text widgets
    prefer='above'  - radio group label
    """
    x0, y0, x1, y1 = rect
    cy = (y0 + y1) / 2
    h = y1 - y0

    same_line = [c for c in lines if abs(((c[2] + c[4]) / 2) - cy) < h * 0.8]
    above_line = [c for c in lines if c[4] <= y0 and y0 - c[4] < h * 2]

    def _join(runs: list[tuple[str, float, float, float, float]]) -> str:
        return " ".join(r[0] for r in sorted(runs, key=lambda r: r[1])).strip()

    if prefer == "right":
        right = [c for c in same_line if c[1] >= x1 and c[1] - x1 < h * 10]
        if right:
            return _join(right).strip()

    if prefer in ("left", "right"):
        left = [c for c in same_line if c[3] <= x0]
        if left:
            return _join(left).strip()

    if above_line:
        return _join(above_line).strip()

    return ""


def read_acroform_widgets(pdf_path: Path) -> dict[int, list[AcroItem]]:
    """Return AcroItem list keyed by page index; empty dict for flat PDFs.

    Uses pypdf for widget structure and pypdfium2 for proximity text labels.
    Radio kids sharing a full_name prefix are grouped into a single radio_group item.
    """
    reader = PdfReader(str(pdf_path))
    if not reader.get_fields():
        return {}

    raw: dict[int, list[_Widget]] = {}
    for page_idx, page in enumerate(reader.pages):
        for annot in page.get(_ANNOTS, []):
            obj = annot.get_object()
            if obj.get(_SUBTYPE) != _SUBTYPE_WIDGET:
                continue

            rect = obj.get(_RECT)
            if rect is None:
                continue

            x0, y0, x1, y1 = (float(v) for v in rect)
            rect = (x0, y0, x1, y1)
            parent = obj.get(_PARENT)
            parent_obj = parent.get_object() if parent else None
            ft = obj.get(_FIELD_TYPE) or (parent_obj and parent_obj.get(_FIELD_TYPE))
            ff = int(obj.get(_FIELD_FLAGS) or (parent_obj and parent_obj.get(_FIELD_FLAGS)) or 0)
            is_radio_kid = ft == _FT_BUTTON and bool(ff & _FF_RADIO)
            is_checkbox = ft == _FT_BUTTON and not is_radio_kid

            tooltip = str(
                obj.get(_TOOLTIP) or (parent_obj and parent_obj.get(_TOOLTIP)) or ""
            ).strip()

            on_state: str | None = None
            if ft == _FT_BUTTON:
                ap = obj.get(_APPEARANCE)
                if ap:
                    n = ap.get(_APPEARANCE_NORMAL)
                    if n:
                        states = [str(k) for k in n if str(k) != "/Off"]
                        on_state = states[0] if states else None

            raw.setdefault(page_idx, []).append(
                _Widget(
                    full_name=_full_name(obj),
                    rect=rect,
                    on_state=on_state,
                    is_radio_kid=is_radio_kid,
                    is_checkbox=is_checkbox,
                    tooltip=tooltip,
                )
            )

    by_page: dict[int, list[AcroItem]] = {}
    for page_idx, widgets in raw.items():
        text_lines = _page_text_lines(pdf_path, page_idx)
        radio_groups: dict[str, AcroItem] = {}
        items: list[AcroItem] = []

        for w in widgets:
            rect = w.rect
            if w.is_radio_kid:
                group_key = ".".join(w.full_name.split(".")[:-1]) or w.full_name
                option_label = _nearest_text(rect, text_lines, prefer="right")
                if group_key not in radio_groups:
                    group_label = _nearest_text(rect, text_lines, prefer="above")
                    radio_groups[group_key] = AcroItem(
                        kind=WidgetKind.RADIO_GROUP,
                        full_name=group_key,
                        page=page_idx,
                        label=group_label,
                        tooltip=w.tooltip,
                    )
                radio_groups[group_key].kids.append((w.on_state or "", rect, option_label))
            elif w.is_checkbox:
                label = _nearest_text(rect, text_lines, prefer="right")
                items.append(
                    AcroItem(
                        kind=WidgetKind.CHECKBOX,
                        full_name=w.full_name,
                        page=page_idx,
                        label=label,
                        rect=rect,
                        on_state=w.on_state,
                        tooltip=w.tooltip,
                    )
                )
            else:
                label = _nearest_text(rect, text_lines, prefer="left")
                items.append(
                    AcroItem(
                        kind=WidgetKind.TEXT,
                        full_name=w.full_name,
                        page=page_idx,
                        label=label,
                        rect=rect,
                        tooltip=w.tooltip,
                    )
                )

        for group in radio_groups.values():
            group.kids.sort(key=lambda k: (-((k[1][1] + k[1][3]) / 2), (k[1][0] + k[1][2]) / 2))

        by_page[page_idx] = items + list(radio_groups.values())

    return by_page


def decode_acroform_value(field: Any, value_map: dict[str, str] | None = None) -> str:
    """Decode a raw pypdf field value to a clean string.

    If value_map is provided (from YAML acroform_values), it is tried first.
    Falls back to: checkbox (/On//Off -> true/false), radio (strip / and _N suffix), text as-is.
    """
    raw = field.value if hasattr(field, "value") else ""
    if not raw or raw == "/":
        return ""

    raw_str = str(raw)

    if value_map and raw_str in value_map:
        return value_map[raw_str]

    states = field.get("/_States_")
    if states and isinstance(raw, str) and raw.startswith("/"):
        val = raw.lstrip("/")
        if set(states) == {"/On", "/Off"}:
            return "true" if val == "On" else "false"
        return re.sub(r"_\d+$", "", val)

    return raw_str
