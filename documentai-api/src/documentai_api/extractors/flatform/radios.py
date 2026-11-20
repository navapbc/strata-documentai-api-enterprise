"""Radio pass: read each radio group's marked option.

A radio group is located by its question text. Each option is found by its printed text, and the
circle beside it is read from the rendered page by pixel density, falling back to Textract's
selection status when the page cannot be read or no circle is found.
"""

from __future__ import annotations

from documentai_api.extractors.flatform.collector import Collector
from documentai_api.extractors.flatform.common import normalize_field_value
from documentai_api.logging import get_logger
from documentai_api.mappings.forms.types import FormDefinition, RadioField
from documentai_api.utils.geometry import BoundingBox
from documentai_api.utils.image import PageCache
from documentai_api.utils.radio_detection import get_checked, read_circle
from documentai_api.utils.strings import normalize_label
from documentai_api.utils.textract_response_parser import Entry, TextractResponseParser

logger = get_logger(__name__)


def _option_circle(
    word: Entry, radio: RadioField, page_cache: PageCache | None
) -> tuple[float, BoundingBox] | None:
    """(dark-pixel density, box) of the circle beside an option's text, or None if unreadable."""
    if page_cache is None:
        return None

    try:
        return read_circle(
            page_cache.get(word.page),
            BoundingBox(Left=word.left, Top=word.top, Width=word.width, Height=word.height),
            radio.circle_position,
        )
    except Exception as e:
        logger.warning(f"Could not read page {word.page} to find radio circles: {e}")
        return None


def _option_word(
    doc: TextractResponseParser, label: str, anchor: Entry, radio: RadioField
) -> Entry | None:
    """The word of an option's printed text that its circle sits beside, nearest the question.

    A one-word option is a word of its own. A longer one ("will have") is found as a run of
    words, and its first word is the one a circle before the text touches, its last otherwise.
    """
    # options are printed inside delimiters ("(hours / days)"), so match without punctuation
    candidates = doc.words.normalized.get(normalize_label(label)) or doc.find_phrase(
        label, anchor.page, edge="start" if radio.circle_position == "before" else "end"
    )
    return TextractResponseParser.nearest(candidates, anchor, radio.options_placement)


def read_radios(
    form: FormDefinition,
    doc: TextractResponseParser,
    anchors: dict[str, Entry],
    page_cache: PageCache | None,
    boxes: dict[str, tuple[int, BoundingBox]] | None = None,
) -> tuple[dict[str, str], set[str]]:
    """Return ({path: option value}, {paths whose reading was ambiguous}) for radio groups.

    When `boxes` is given, each group whose marked option's circle was found by pixel gets
    (page, that circle's box) in it.

    Each option is located by its printed text, nearest to the group's question text. The
    circle is then found at the field's `circle_position` relative to that text and read by
    pixel density. If the page can't be read, or no circle is found, the option's Textract
    selection status is used instead.
    """
    values: dict[str, str] = {}
    ambiguous: set[str] = set()

    for schema_path, radio in form.radios.items():
        anchor = anchors.get(schema_path)
        if anchor is None:
            continue

        selected: list[str] = []
        densities: list[tuple[float, str]] = []
        circles: dict[str, tuple[int, BoundingBox]] = {}
        for option in radio.options:
            word = _option_word(doc, option.label, anchor, radio)
            circle = _option_circle(word, radio, page_cache) if word is not None else None
            if circle is not None and word is not None:
                densities.append((circle[0], option.value))
                circles[option.value] = (word.page, circle[1])
                continue

            selection = TextractResponseParser.nearest(
                doc.kv.occurrences(option.label), anchor, radio.options_placement
            )
            if selection is not None and selection.value == "SELECTED":
                selected.append(option.value)

        value, is_ambiguous = get_checked(densities, selected)
        if value is not None:
            values[schema_path] = value
            if boxes is not None and value in circles:
                boxes[schema_path] = circles[value]
            if is_ambiguous:
                ambiguous.add(schema_path)

    return values, ambiguous


def match_radios(
    form: FormDefinition,
    doc: TextractResponseParser,
    anchors: dict[str, Entry],
    collector: Collector,
    page_cache: PageCache | None,
) -> None:
    """Radio pass: resolve marked radio options by pixel density or Textract selection."""
    boxes: dict[str, tuple[int, BoundingBox]] = {}
    radio_values, ambiguous = read_radios(form, doc, anchors, page_cache, boxes)
    for schema_path, value in radio_values.items():
        if schema_path in boxes:
            collector.store_geometry(schema_path, *boxes[schema_path])
        value, fmt_valid = normalize_field_value(form, schema_path, value)
        collector.store(schema_path, value, fmt_valid and schema_path not in ambiguous)
