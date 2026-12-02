"""Checkbox passes: read yes/no questions and labelled checkboxes.

A yes/no question is located by its printed text; its Yes and No boxes are the nearest key/value
(or word and selection element) on its row. A labelled checkbox is read from the box beside its
label, by pixel density, with Textract's status kept when the page cannot be read or no box is
found.
"""

from __future__ import annotations

from collections import Counter, defaultdict

from documentai_api.constants.forms import YES_CHECKBOX
from documentai_api.extractors.flatform.collector import Collector
from documentai_api.extractors.flatform.common import (
    label_lines,
    normalize_field_value,
    row_sort_key,
)
from documentai_api.logging import get_logger
from documentai_api.mappings.forms.types import FormDefinition
from documentai_api.utils.form_output import parse_path
from documentai_api.utils.geometry import BoundingBox
from documentai_api.utils.image import PageCache
from documentai_api.utils.radio_detection import DENSITY_THRESHOLD, read_circle
from documentai_api.utils.strings import normalize_label
from documentai_api.utils.textract_response_parser import Entry, TextractResponseParser

logger = get_logger(__name__)

# How far (page fraction) a label's first word may sit from the label's own corner.
_FIRST_WORD_MAX_DISTANCE = 0.02


# ============================================================================
# Yes / no
# ============================================================================


def yes_no_anchors(form: FormDefinition, doc: TextractResponseParser) -> dict[str, Entry]:
    """Where each yes/no question is printed: group path -> its anchor (the question's last word).

    Each question is found by its text on the field's page, and repeated questions on a page are
    taken in spec order.
    """
    groups: dict[tuple[str, int | None], list[str]] = defaultdict(list)
    for schema_path, (question, _) in form.yes_no_fields.items():
        group = schema_path.rsplit(".", 1)[0]
        keyed = groups[(question, form.field_pages.get(schema_path))]
        if group not in keyed:
            keyed.append(group)

    for keyed in groups.values():
        keyed.sort(key=lambda g: row_sort_key(form, f"{g}.{YES_CHECKBOX}"))

    anchors: dict[str, Entry] = {}
    for (question, page), keyed in groups.items():
        questions = label_lines(doc, question, page)
        for index, group in enumerate(keyed):
            if index < len(questions):
                anchors[group] = questions[index]

    return anchors


def match_yes_no(
    form: FormDefinition,
    doc: TextractResponseParser,
    collector: Collector,
    anchors: dict[str, Entry],
) -> None:
    """Yes/no checkbox pass: read the Yes / No box beside each question.

    The option is the nearest key/value for its label on the question's row; if Textract
    returned no key, the nearest word is used and the selection element beside it is read.
    Groups a table column already supplied are left alone.
    """
    side = form.circle_position
    for schema_path, (_, option) in form.yes_no_fields.items():
        group = schema_path.rsplit(".", 1)[0]
        anchor = anchors.get(group)
        if anchor is None or group in collector.table_groups_done:
            continue

        # The options usually follow the question on its last line; failing that they sit on the
        # line below it, starting at the left margin.
        status = ""
        for where, origin in (("after", anchor), ("below", doc.line_start(anchor))):
            found = TextractResponseParser.nearest(doc.kv.occurrences(option), origin, where)
            status = found.value if found else ""
            if not status:
                word = TextractResponseParser.nearest(doc.words.occurrences(option), origin, where)
                box = doc.selection_beside(word, side) if word else None
                status = box.value if box else ""

            if status:
                break

        if not status:
            continue

        value, fmt_valid = normalize_field_value(form, schema_path, status)
        collector.store(schema_path, value, fmt_valid)


# ============================================================================
# Labelled checkboxes
# ============================================================================


def _first_word(doc: TextractResponseParser, anchor: Entry) -> Entry | None:
    """The first word of the text `anchor` starts: the word nearest its top-left corner.

    A label's box sits beside its first word, and a wrapped label's own height would throw off the
    box search, so the search is anchored on that one word.
    """
    # a label found as a phrase is anchored on its last word, so start from the line's left edge
    anchor = doc.line_start(anchor, stop_at_boxes=True)
    best: tuple[float, Entry] | None = None
    for word in doc.word_sequence:
        if word.page != anchor.page:
            continue
        distance = (word.left - anchor.left) ** 2 + (word.top - anchor.top) ** 2
        if best is None or distance < best[0]:
            best = (distance, word)

    if best is None or best[0] > _FIRST_WORD_MAX_DISTANCE**2:
        return None
    return best[1]


def _starts_label(word: Entry, label: str) -> bool:
    """Whether `word` is the first word of `label`, or a printed question number before it."""
    expected = normalize_label(label).split(" ", 1)[0]
    found = normalize_label(word.value)
    return found == expected or found.isdigit()


def read_checkboxes(
    form: FormDefinition,
    doc: TextractResponseParser,
    anchors: dict[str, Entry],
    page_cache: PageCache | None,
    boxes: dict[str, tuple[int, BoundingBox]] | None = None,
) -> dict[str, bool]:
    """Return {path: is the box marked} for each labelled checkbox whose box can be found.

    When `boxes` is given, each checkbox read by pixel gets (page, its box) in it.

    The box is looked for at the form's `circle_position` of the label's first word and read by
    pixel density. A checkbox with no label anchor, whose label is repeated on its page, or whose
    box is not found, is left out.
    """
    if page_cache is None:
        return {}

    # A label printed several times on a page ("Child" down a grid) is told apart only by its order
    # in the spec, which can land an anchor on a neighbour's box. Those stay with Textract, whose
    # status comes attached to its own key.
    key_of = {
        path: (label, form.field_pages.get(path))
        for label, paths in form.textract_fields.items()
        for path in paths
        if form.types.get(path) == "checkbox"
    }
    printed = Counter(key_of.values())

    side = form.circle_position
    marked: dict[str, bool] = {}
    for schema_path, anchor in anchors.items():
        if form.types.get(schema_path) != "checkbox" or schema_path in form.radios:
            continue
        key = key_of.get(schema_path)
        if key is None or printed[key] > 1:
            continue

        word = _first_word(doc, anchor)
        if word is None or not _starts_label(word, key[0]):
            continue

        try:
            circle = read_circle(
                page_cache.get(word.page),
                BoundingBox(Left=word.left, Top=word.top, Width=word.width, Height=word.height),
                side,
            )
        except Exception as e:
            logger.warning(f"Could not read page {word.page} to find checkboxes: {e}")
            continue

        if circle is not None:
            marked[schema_path] = circle[0] > DENSITY_THRESHOLD
            if boxes is not None:
                boxes[schema_path] = (word.page, circle[1])

    return marked


def match_checkboxes(
    form: FormDefinition,
    doc: TextractResponseParser,
    anchors: dict[str, Entry],
    collector: Collector,
    page_cache: PageCache | None,
) -> None:
    """Checkbox pass: the box's pixels decide; Textract's status stays where no box was read.

    A reading that disagrees with what Textract gave is stored with lower confidence.
    """
    boxes: dict[str, tuple[int, BoundingBox]] = {}
    for schema_path, is_marked in read_checkboxes(form, doc, anchors, page_cache, boxes).items():
        if schema_path in boxes:
            collector.store_geometry(schema_path, *boxes[schema_path])
        value, fmt_valid = normalize_field_value(
            form, schema_path, "SELECTED" if is_marked else "NOT_SELECTED"
        )
        parsed = parse_path(schema_path)
        previous = (
            collector.raw.get(parsed.section, {}).get(parsed.levels, {}).get(parsed.field)
            if parsed
            else None
        )
        collector.store(schema_path, value, fmt_valid and previous in (None, value))
