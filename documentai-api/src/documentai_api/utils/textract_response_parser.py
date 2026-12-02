"""Textract response parsing: standard forms and AnalyzeID."""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, ClassVar

import trp  # type: ignore[import-untyped]
from PIL import Image

from documentai_api.logging import get_logger
from documentai_api.utils.geometry import BoundingBox
from documentai_api.utils.image import measure_bbox_density, render_page
from documentai_api.utils.strings import normalize_label
from documentai_api.utils.textract import is_page, is_selection_element, is_word

logger = get_logger(__name__)

# Textract selection status -> output value for `type = "checkbox"` fields
# (same values the AcroForm path produces).
SELECTION_VALUES = {"SELECTED": "true", "NOT_SELECTED": "false"}

SUBSTRING_MIN_WORDS = 4  # shorter labels ("Date", "Other") only ever match a whole key

_ROW_TOLERANCE = 0.006  # fields whose tops differ by less than this (page fraction) share a row


_NUMBER_PREFIX = re.compile(r"^\d+ ")


def _exact(text: str) -> str:
    """Case- and whitespace-insensitive, but punctuation-sensitive."""
    return re.sub(r"\s+", " ", text.lower()).strip()


@dataclass(frozen=True)
class SearchWindow:
    """Bounds relative to an anchor entry, in multiples of the anchor's text height."""

    left: float
    right: float
    above: float
    below: float


@dataclass
class Entry:
    """One Textract key/value: its value text and where its key sits (page fractions)."""

    value: str
    page: int
    left: float
    top: float
    width: float = 0.0
    height: float = 0.0
    handwritten: bool = False  # a word Textract read as handwriting, not print
    value_left: float | None = None  # bounding box of the value cell, if Textract returned one
    value_top: float | None = None
    value_width: float | None = None
    value_height: float | None = None


@dataclass
class TableData:
    """One table on a page: every row's cell text, header row included."""

    page: int
    rows: list[list[str]]


@dataclass
class KeyValues:
    """Textract key/values in page/reading order, indexed two ways."""

    exact: dict[str, list[Entry]] = field(default_factory=dict)
    normalized: dict[str, list[Entry]] = field(default_factory=dict)

    def add(self, entry: Entry) -> None:
        self.exact.setdefault(_exact(entry.value), []).append(entry)
        self.normalized.setdefault(normalize_label(entry.value), []).append(entry)

    def occurrences(
        self, label: str, reserved: frozenset[str] = frozenset(), contained: bool = True
    ) -> list[Entry]:
        """Entries for `label`: exact (punctuation-sensitive) matches, else normalized, else contained.

        Exact comes first so "Other" (a checkbox) is not confused with "Other:" (a text
        field elsewhere on the form), while a label whose punctuation Textract drops or
        adds still matches. Next, a key that is the label after a printed question number ("(2)"). Failing those, a label of at least SUBSTRING_MIN_WORDS words matches
        any key that contains it on word boundaries ("(2) Provide your best estimate..."
        for "Provide your best estimate..."), unless that key is, normalized, one of the
        `reserved` labels (another field's own label). `contained=False` skips that last tier.
        """
        found = self.exact.get(_exact(label)) or self.normalized.get(normalize_label(label))
        if found:
            return found
        needle = normalize_label(label)
        # a key that only adds the printed question number: "(2) Employer name:" for "Employer name"
        numbered = [
            entry
            for key, entries in self.normalized.items()
            if _NUMBER_PREFIX.sub("", key, count=1) == needle and key != needle
            for entry in entries
        ]
        if numbered:
            return numbered
        if not contained or len(needle.split()) < SUBSTRING_MIN_WORDS:
            return []
        padded = f" {needle} "
        return [
            entry
            for key, entries in self.normalized.items()
            if key not in reserved and padded in f" {key} "
            for entry in entries
        ]


def _value_box(value: Any) -> tuple[float, float, float, float] | None:
    """(left, top, width, height) of a key's value.

    Textract's value block covers the whole blank, including printed text inside it such as a
    "(mm/dd/yyyy)" hint, so a text value is boxed by its own words. A value with no words (a
    selection element) keeps the block's box.
    """
    if not value or not value.geometry:
        return None
    words = [c for c in value.content if hasattr(c, "text") and c.geometry]
    boxes = [w.geometry.boundingBox for w in words] or [value.geometry.boundingBox]
    left = min(b.left for b in boxes)
    top = min(b.top for b in boxes)
    right = max(b.left + b.width for b in boxes)
    bottom = max(b.top + b.height for b in boxes)
    return left, top, right - left, bottom - top


class TextractResponseParser:
    OPTION_WINDOWS: ClassVar[dict[str, SearchWindow]] = {
        "after": SearchWindow(
            left=-1.1, right=66.0, above=-1.3, below=3.3
        ),  # same line, or the line a long list wraps to
        "above": SearchWindow(left=-3.3, right=61.0, above=-5.0, below=-0.7),
        "below": SearchWindow(left=-3.3, right=61.0, above=0.7, below=5.0),
    }
    VALUE_PLACEMENT_WINDOWS: ClassVar[dict[str, SearchWindow]] = {
        "after": SearchWindow(left=-1.1, right=66.0, above=-1.3, below=3.3),
        # a value that precedes its caption ("5 (hours per day)") sits on the caption's row
        "before": SearchWindow(left=-66.0, right=-0.1, above=-1.3, below=1.3),
        # a value centred over or under its caption starts left of the caption's own left edge
        # and handwriting is tall, so its box top can sit several text heights above the caption
        "above": SearchWindow(left=-12.0, right=61.0, above=-5.0, below=-0.7),
        "below": SearchWindow(left=-12.0, right=61.0, above=0.7, below=5.0),
    }
    _FALLBACK_TEXT_HEIGHT = 0.009

    def __init__(self, blocks: list[dict[str, Any]], file_bytes: bytes | None = None) -> None:
        self._file_bytes = file_bytes
        self._blocks = blocks
        self.words = KeyValues()
        self.lines = KeyValues()
        self._selection_blocks = [b for b in blocks if is_selection_element(b)]
        self.kv = KeyValues()
        # selection elements (checkbox squares): value is Textract's SelectionStatus
        self.selections: list[Entry] = []
        self.tables: dict[tuple[str, int], list[list[str]]] = {}
        self.table_list: list[TableData] = []
        # every word in reading order (Textract's block order), for matching a label across lines
        self.word_sequence: list[Entry] = []

        self._index_trp(blocks)

    @staticmethod
    def _row_order(items: list[Any], key: Callable[[Any], Any]) -> list[Any]:
        result: list[Any] = []
        row: list[Any] = []
        row_top = 0.0
        for item in sorted(items, key=lambda i: key(i).top):
            top = key(item).top
            if row and top - row_top > _ROW_TOLERANCE:
                result.extend(sorted(row, key=lambda i: key(i).left))
                row = []
            if not row:
                row_top = top
            row.append(item)
        result.extend(sorted(row, key=lambda i: key(i).left))
        return result

    @classmethod
    def _reading_order(cls, fields: list[Any]) -> list[Any]:
        return cls._row_order(fields, key=lambda f: f.key.geometry.boundingBox)

    @classmethod
    def _index_lines(cls, lines: list[Any], page_number: int, result: KeyValues) -> None:
        for line in cls._row_order(lines, key=lambda ln: ln.geometry.boundingBox):
            box = line.geometry.boundingBox

            result.add(
                Entry(
                    line.text.strip(),
                    page_number,
                    box.left,
                    box.top,
                    box.width,
                    box.height,
                )
            )

    def _index_trp(self, blocks: list[dict[str, Any]]) -> None:
        for b in self._selection_blocks:
            box = b["Geometry"]["BoundingBox"]
            self.selections.append(
                Entry(
                    b.get("SelectionStatus", ""),
                    b.get("Page", 1),
                    box["Left"],
                    box["Top"],
                    box["Width"],
                    box["Height"],
                )
            )

        for b in blocks:
            if is_word(b) and b.get("Text", "").strip():
                box = b["Geometry"]["BoundingBox"]
                word = Entry(
                    b["Text"].strip(),
                    b.get("Page", 1),
                    box["Left"],
                    box["Top"],
                    box["Width"],
                    box["Height"],
                    handwritten=b.get("TextType") == "HANDWRITING",
                )
                self.words.add(word)
                self.word_sequence.append(word)

        if not any(is_page(b) for b in blocks):
            blocks = [
                {
                    "Id": "_page",
                    "BlockType": "PAGE",
                    "Geometry": {
                        "BoundingBox": {"Left": 0, "Top": 0, "Width": 1, "Height": 1},
                        "Polygon": [],
                    },
                },
                *blocks,
            ]

        doc = trp.Document({"Blocks": blocks, "DocumentMetadata": {"Pages": 1}})
        for page_number, page in enumerate(doc.pages, start=1):
            self._index_lines(
                [line for line in page.lines if line.text.strip()], page_number, self.lines
            )
            fields = [f for f in page.form.fields if f.key and f.key.text.strip()]
            for f in self._reading_order(fields):
                key = f.key.text.strip()
                box = f.key.geometry.boundingBox
                vbox = _value_box(f.value)
                entry = Entry(
                    f.value.text.strip() if f.value else "",
                    page_number,
                    box.left,
                    box.top,
                    box.width,
                    box.height,
                    value_left=vbox[0] if vbox else None,
                    value_top=vbox[1] if vbox else None,
                    value_width=vbox[2] if vbox else None,
                    value_height=vbox[3] if vbox else None,
                )
                self.kv.exact.setdefault(_exact(key), []).append(entry)
                self.kv.normalized.setdefault(normalize_label(key), []).append(entry)

            for table in page.tables:
                if not table.rows:
                    continue
                self.table_list.append(
                    TableData(
                        page_number,
                        [[c.text.strip() for c in row.cells] for row in table.rows],
                    )
                )
                for col_i, header_cell in enumerate(table.rows[0].cells):
                    header = header_cell.text.strip()
                    if not header:
                        continue
                    col = col_i + 1
                    values = [
                        row.cells[col_i].text.strip()
                        for row in table.rows[1:]
                        if col_i < len(row.cells)
                    ]
                    self.tables.setdefault((header, col), []).append(values)

    def find_value_word(self, value: str, anchor: Entry, placement: str) -> Entry | None:
        """Find the word matching `value` closest to `anchor` in the given placement direction.

        Used as a geometry fallback for value_placement fields, where the KV value block
        has no geometry but the printed word can be located by position.
        """
        candidates = self.words.occurrences(value)
        return self.nearest(candidates, anchor, placement, self.VALUE_PLACEMENT_WINDOWS)

    @staticmethod
    def nearest(
        entries: list[Entry],
        anchor: Entry,
        placement: str,
        windows: dict[str, SearchWindow] = OPTION_WINDOWS,
    ) -> Entry | None:
        """The entry that best matches where `anchor`'s options (or value) sit, on its page.

        Among entries in the window, the one best aligned with the question wins (same row for
        "before" and "after", same column for "above" and "below") before distance along the
        other axis.
        """
        unit = anchor.height or TextractResponseParser._FALLBACK_TEXT_HEIGHT
        w = windows[placement]
        weight_x, weight_y = (1.0, 10.0) if placement in ("before", "after") else (10.0, 1.0)

        nearby = [
            ((weight_x * dx) ** 2 + (weight_y * dy) ** 2, e)
            for e in entries
            if e.page == anchor.page
            and w.left <= (dx := (e.left - anchor.left) / unit) <= w.right
            and w.above <= (dy := (e.top - anchor.top) / unit) <= w.below
        ]
        return min(nearby, key=lambda t: t[0])[1] if nearby else None

    # how far (page fractions) a word may sit from the last one on its row or from the phrase's
    # left edge
    _PHRASE_GAP = 0.12

    @staticmethod
    def _phrase_distance(previous: Entry, word: Entry) -> tuple[int, float]:
        """Rank candidates for a phrase's next word: same row first, then the closest."""
        unit = previous.height or TextractResponseParser._FALLBACK_TEXT_HEIGHT
        drop = word.top - previous.top
        if abs(drop) <= 0.5 * unit:
            return 0, word.left - (previous.left + previous.width)
        return 1, drop

    def _continues(self, previous: Entry, word: Entry, first: Entry) -> bool:
        """Whether `word` follows `previous` in a phrase that starts at `first`.

        It is on the same row just after it, or on a following line starting near where the
        phrase started (a wrap). Textract interleaves the lines of neighbouring table cells, so
        the words of a wrapped label are not consecutive in its output; position decides.
        """
        unit = previous.height or self._FALLBACK_TEXT_HEIGHT
        drop = word.top - previous.top
        if abs(drop) <= 0.5 * unit:
            gap = word.left - (previous.left + previous.width)
            return -0.005 <= gap <= self._PHRASE_GAP
        return 0.5 * unit < drop <= 2.5 * unit and abs(word.left - first.left) <= self._PHRASE_GAP

    def find_phrase(self, label: str, page: int | None = None, edge: str = "end") -> list[Entry]:
        """Where `label` is printed as a run of words, however it wraps across lines.

        Punctuation and case are ignored. Returns the last word of each run, in reading order,
        since that is where an answer printed after the label begins. `edge="start"` returns the
        first word of each run instead, where something printed after an answer begins.
        """
        wanted = normalize_label(label).split()
        if not wanted:
            return []
        words = [
            (norm, w)
            for w in self.word_sequence
            if (page is None or w.page == page) and (norm := normalize_label(w.value))
        ]
        runs: dict[tuple[int, float, float], tuple[Entry, Entry]] = {}
        for norm, first in words:
            if norm != wanted[0]:
                continue
            previous = first
            for token in wanted[1:]:
                # chosen by position, not by Textract's sequence, which can shuffle a line's words
                nearest = min(
                    (
                        (self._phrase_distance(previous, w), k, w)
                        for k, (n, w) in enumerate(words)
                        if n == token and self._continues(previous, w, first)
                    ),
                    key=lambda c: c[:2],
                    default=None,
                )
                if nearest is None:
                    break
                previous = nearest[2]
            else:
                # runs may skip a word ("is / is not attached" read from the first "is"), so of the
                # runs that end on one word, the tightest is the one printed there
                key = (previous.page, previous.left, previous.top)
                held = runs.get(key)
                if held is None or self._span(first, previous) < self._span(*held):
                    runs[key] = (first, previous)
        return [first if edge == "start" else last for first, last in runs.values()]

    @staticmethod
    def _span(first: Entry, last: Entry) -> float:
        """How far a run's first word is from its last: a tighter run skipped fewer words."""
        return math.hypot(last.left - first.left, last.top - first.top)

    def line_start(self, anchor: Entry, stop_at_boxes: bool = False) -> Entry:
        """`anchor` moved to the left edge of the line of text it ends.

        Words are followed leftwards on the same row while they stay close together, so a word in
        another column of the row is not taken for part of the line. With `stop_at_boxes`, a
        selection element between two words also ends the walk: it starts the next label.
        """
        unit = anchor.height or self._FALLBACK_TEXT_HEIGHT
        row = sorted(
            (
                w
                for w in self.word_sequence
                if w.page == anchor.page
                and abs(w.top - anchor.top) <= 0.5 * unit
                and w.left < anchor.left
            ),
            key=lambda w: w.left,
            reverse=True,
        )
        left = anchor.left
        for word in row:
            right = word.left + word.width
            if left - right > self._PHRASE_GAP or (
                stop_at_boxes and self._selection_between(anchor, right, left)
            ):
                break
            left = word.left
        return Entry(anchor.value, anchor.page, left, anchor.top, anchor.width, anchor.height)

    def _selection_between(self, anchor: Entry, right: float, left: float) -> bool:
        """Whether a selection element on `anchor`'s row lies between `right` and `left`.

        A box between two words starts the next label, so a line does not run across it.
        """
        unit = anchor.height or self._FALLBACK_TEXT_HEIGHT
        center = anchor.top + anchor.height / 2
        return any(
            e.page == anchor.page
            and abs((e.top + e.height / 2) - center) <= 0.8 * unit
            and e.left >= right
            and e.left + e.width <= left
            for e in self.selections
        )

    def selection_beside(self, anchor: Entry, side: str = "before") -> Entry | None:
        """The selection element touching `anchor`'s text on `side` ("before" or "after"), same row.

        Used for a checkbox whose label Textract did not return as a key. The nearest
        element on the anchor's page wins, within a few text heights of the label.
        """
        unit = anchor.height or self._FALLBACK_TEXT_HEIGHT
        best: tuple[float, Entry] | None = None
        for e in self.selections:
            if e.page != anchor.page:
                continue
            if abs((e.top + e.height / 2) - (anchor.top + anchor.height / 2)) > 0.8 * unit:
                continue
            gap = (
                (anchor.left - (e.left + e.width)) / unit
                if side == "before"
                else (e.left - (anchor.left + anchor.width)) / unit
            )
            if -0.5 <= gap <= 3.0 and (best is None or gap < best[0]):
                best = (gap, e)
        return best[1] if best else None

    def resolve_checkboxes(self) -> dict[str, bool]:
        """Return {block_id: is_checked} for every SELECTION_ELEMENT block."""
        from documentai_api.utils.radio_detection import DENSITY_THRESHOLD

        if self._file_bytes is None:
            raise ValueError("file_bytes required for resolve_checkboxes")

        page_images: dict[int, Image.Image] = {}
        result: dict[str, bool] = {}

        for block in self._selection_blocks:
            page_num = block.get("Page", 1)
            if page_num not in page_images:
                page_images[page_num] = render_page(self._file_bytes, page_num - 1)

            bbox_dict = block.get("Geometry", {}).get("BoundingBox", {})
            if not bbox_dict:
                result[block["Id"]] = False
                continue

            bbox = BoundingBox(
                Left=bbox_dict["Left"],
                Top=bbox_dict["Top"],
                Width=bbox_dict["Width"],
                Height=bbox_dict["Height"],
            )
            result[block["Id"]] = (
                measure_bbox_density(page_images[page_num], bbox) > DENSITY_THRESHOLD
            )

        return result
