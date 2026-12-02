"""Label passes: read fields printed as a label with a value beside it.

`match_kv` resolves every textract label to its Textract key/value entry (or, failing that, to
the label's line) and records the anchors the later passes use. `match_nearby` then fills fields
the KV pass left empty from the nearest line of text.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace

from documentai_api.extractors.flatform.collector import Collector
from documentai_api.extractors.flatform.common import (
    label_lines,
    normalize_field_value,
    row_sort_key,
)
from documentai_api.mappings.forms.types import FormDefinition
from documentai_api.utils.form_output import parse_path
from documentai_api.utils.geometry import BoundingBox
from documentai_api.utils.normalizers import NORMALIZERS, normalize_value
from documentai_api.utils.strings import normalize_label
from documentai_api.utils.textract_response_parser import (
    SELECTION_VALUES,
    Entry,
    SearchWindow,
    TextractResponseParser,
)


@dataclass
class Target:
    """A schema path fed by one occurrence of a label."""

    idx: tuple[int, ...]
    path: str
    radio: bool


def nearest_to_question(
    candidates: list[Entry], question: Entry, doc: TextractResponseParser
) -> Entry | None:
    """The candidate beside a question: on its last line to the right, or on the line below."""
    for origin in (question, doc.line_start(question)):
        found = TextractResponseParser.nearest(candidates, origin, "after")
        if found is not None:
            return found
    return None


def anchor_on_line(
    form: FormDefinition,
    doc: TextractResponseParser,
    target: Target,
    label: str,
    page: int | None,
    occurrence_i: int,
) -> tuple[Entry | None, str]:
    """Fallback when Textract returned no key for `label`: anchor on the label's LINE.

    A checkbox takes the status of the selection element beside the label. A text field with
    a `value_placement` only needs the anchor; the value-placement pass reads its value.
    Returns (anchor, value); value is "" when there is none to read yet.
    """
    is_checkbox = form.types.get(target.path) == "checkbox"
    if target.radio:
        # a question whose printed line the options' boxes split into several lines: anchor on
        # where its words begin, so the options lie after the anchor
        starts = doc.find_phrase(label, page, edge="start")
        return (starts[occurrence_i], "") if occurrence_i < len(starts) else (None, "")

    if not is_checkbox and target.path not in form.value_placements:
        return None, ""

    lines = label_lines(doc, label, page)
    if occurrence_i >= len(lines):
        fragment = form.text_fragment_above.get(target.path)
        if fragment:
            match = next(
                (
                    e
                    for entries in doc.lines.normalized.values()
                    for e in entries
                    if (page is None or e.page == page)
                    and (
                        fragment in e.value or fragment.replace(" ", "") in e.value.replace(" ", "")
                    )
                ),
                None,
            )
            return (doc.line_start(match), "") if match else (None, "")
        return None, ""
    anchor = lines[occurrence_i]
    if not is_checkbox:
        return anchor, ""

    box = doc.selection_beside(anchor, form.circle_position)
    return anchor, box.value if box else ""


def _group_targets(form: FormDefinition) -> dict[tuple[str, int | None, bool], list[Target]]:
    """Group the textract fields by (label, page, is_checkbox), each group in reading order.

    A label repeated across pages is told apart by page, and repeats on one page are taken in
    spec order, which is reading order. A checkbox and a text field can share one printed label
    ("Other" + its write-in), so they are counted separately and both anchor on the same
    occurrence.
    """
    targets: dict[tuple[str, int | None, bool], list[Target]] = defaultdict(list)
    for label, schema_paths in form.textract_fields.items():
        for schema_path in schema_paths:
            page = form.field_pages.get(schema_path)
            is_checkbox = form.types.get(schema_path) == "checkbox"
            targets[(label, page, is_checkbox)].append(
                Target(row_sort_key(form, schema_path), schema_path, schema_path in form.radios)
            )
    for paths in targets.values():
        paths.sort(key=lambda t: t.idx)

    return targets


def _resolve_target(
    form: FormDefinition,
    doc: TextractResponseParser,
    target: Target,
    label: str,
    page: int | None,
    is_checkbox: bool,
    occurrence_i: int,
    question_anchors: dict[str, Entry],
) -> tuple[Entry | None, str]:
    """Find the anchor entry for one target and the raw value read from it.

    Returns (anchor, value); anchor is None when the label was not found, value is "" when
    there is nothing to store (radios are read later, from pixels).
    """
    source = doc.lines if target.radio else doc.kv
    reserved = frozenset(normalize_label(lbl) for lbl in form.textract_fields if lbl != label)
    # a field with a value_placement is read from where its label ends, so a longer key that only
    # contains the label (and may hold the value too) is not its anchor
    contained = target.path not in form.value_placements
    occurrences = [
        e for e in source.occurrences(label, reserved, contained) if page is None or e.page == page
    ]
    question = question_anchors.get(target.path.rsplit(".", 1)[0])
    if question is not None and not target.radio and not is_checkbox:
        # a follow-up of a yes/no question ("If yes, who?") sits beside that question;
        # counting labels down the page would shift whenever a blank has no key
        entry = nearest_to_question(occurrences, question, doc)
    else:
        entry = occurrences[occurrence_i] if occurrence_i < len(occurrences) else None

    if entry is None:
        return anchor_on_line(form, doc, target, label, page, occurrence_i)

    if target.radio:
        return entry, ""

    if not is_checkbox and entry.value in SELECTION_VALUES:
        # a checkbox sharing this label: its state is not this field's text
        return entry, ""
    return entry, entry.value


def match_kv(
    form: FormDefinition,
    doc: TextractResponseParser,
    collector: Collector,
    question_anchors: dict[str, Entry],
) -> dict[str, Entry]:
    """KV pass: store each textract_fields value (unless its field declares a value_placement); return each path's anchor for later passes."""
    anchors: dict[str, Entry] = {}
    for (label, page, is_checkbox), label_targets in _group_targets(form).items():
        for occurrence_i, target in enumerate(label_targets):
            anchor, value = _resolve_target(
                form, doc, target, label, page, is_checkbox, occurrence_i, question_anchors
            )
            if anchor is None:
                continue
            anchors[target.path] = anchor
            # a declared value_placement says where the value is printed, so it beats Textract's
            # key/value pairing, which can pair a value with the wrong key
            if value and target.path not in form.value_placements:
                text, fmt_valid = normalize_field_value(form, target.path, value)
                collector.store(target.path, text, fmt_valid)
    return anchors


# Handwriting rides higher than the print it follows, so a word may sit further above its anchor
# than a printed line would.
# `text_fragment_after` value meaning "the value runs to the end of its row"
END_OF_LINE = "EOL"

_WORD_VALUE_WINDOWS = {
    **TextractResponseParser.VALUE_PLACEMENT_WINDOWS,
    "after": SearchWindow(left=-1.1, right=66.0, above=-3.0, below=3.3),
    "before": SearchWindow(left=-66.0, right=-0.1, above=-3.0, below=1.3),
}


def match_nearby(
    form: FormDefinition,
    doc: TextractResponseParser,
    anchors: dict[str, Entry],
    collector: Collector,
) -> None:
    """Value-placement pass: fill fields the KV pass left empty (or format-invalid).

    A field with a normalizing format (a date) reads the nearest word of that shape, handwriting
    first, since Textract often merges a handwritten value into the printed line around it.
    Each word fills one field, so two dates on one row go to the two anchors in spec order.
    Any other field takes the nearest line of text.
    """
    if not form.value_placements:
        return

    known_label_norms: set[str] = {normalize_label(lbl) for lbl in form.textract_fields} | {
        normalize_label(opt.label) for radio in form.radios.values() for opt in radio.options
    }
    all_line_entries = [e for entries in doc.lines.normalized.values() for e in entries]
    all_words = [e for entries in doc.words.normalized.values() for e in entries]
    used_words: set[tuple[int, float, float]] = set()

    for schema_path, placement in form.value_placements.items():
        p = parse_path(schema_path)
        if not p or collector.has_valid(p):
            continue
        anchor = anchors.get(schema_path)
        if anchor is None:
            continue

        fmt = form.formats.get(schema_path)
        text_fragment_after = form.text_fragment_after.get(schema_path)
        stop = _stop_after(doc, anchor, text_fragment_after) if text_fragment_after else None
        taken: list[Entry] = []
        if fmt in NORMALIZERS:
            word = _nearest_word(all_words, anchor, placement, fmt, used_words, stop)
            taken = [word] if word else []
        else:
            # free text: up to the printed text that follows it, else the handwriting to row end
            taken = []
            if placement == "after":
                taken = _words_before(
                    all_words, anchor, stop, used_words, handwritten_only=stop is None
                )
                if not taken and stop is None:
                    # a typed form: nothing is handwritten, so take the words after the label
                    taken = _words_before(all_words, anchor, stop, used_words)
            if not taken and stop is None:
                # a stop word that was found ends the value: no words between it and the label
                # means the blank is empty, not that the next printed line is the answer
                stop_line = _stop_below(doc, anchor, form.text_fragment_below.get(schema_path))
                line = TextractResponseParser.nearest(
                    [
                        e
                        for e in all_line_entries
                        if normalize_label(e.value) not in known_label_norms
                        and (stop_line is None or _above_row(e, stop_line))
                    ],
                    anchor,
                    placement,
                    TextractResponseParser.VALUE_PLACEMENT_WINDOWS,
                )
                taken = [line] if line else []
        text = " ".join(e.value for e in taken)
        if not text:
            continue

        value, fmt_valid = normalize_value(fmt, text)
        if not fmt_valid:
            continue

        used_words.update((e.page, e.left, e.top) for e in taken)
        collector.store(schema_path, value)
        collector.store_geometry(schema_path, taken[0].page, _union_box(taken))
        collector.add_nearby_key(p)


def _union_box(entries: list[Entry]) -> BoundingBox:
    """The smallest box covering all `entries`."""
    left = min(e.left for e in entries)
    top = min(e.top for e in entries)
    right = max(e.left + e.width for e in entries)
    bottom = max(e.top + e.height for e in entries)
    return BoundingBox(Left=left, Top=top, Width=right - left, Height=bottom - top)


def _after_edge(anchor: Entry) -> Entry:
    """`anchor` reduced to its right edge: an `after` value starts there, not at the left."""
    return replace(anchor, left=anchor.left + anchor.width, width=0.0)


def _stop_after(doc: TextractResponseParser, anchor: Entry, text: str) -> Entry | None:
    """The first word of `text` printed after `anchor` on its row, where the value ends.

    `EOL` stands for the end of the row, for a value with no printed text after it.
    """
    if text == END_OF_LINE:
        return replace(anchor, value="", left=1.0, width=0.0)
    unit = anchor.height or TextractResponseParser._FALLBACK_TEXT_HEIGHT
    edge = _after_edge(anchor)
    after = [
        w
        for w in doc.find_phrase(text, anchor.page, edge="start")
        if abs(w.top - anchor.top) <= unit and w.left >= edge.left - unit
    ]
    return min(after, key=lambda w: w.left, default=None)


def _above_row(line: Entry, stop: Entry) -> bool:
    """Whether `line` lies above `stop`'s row, not on it.

    Textract splits a printed row into several lines whose tops differ by a hair (around a
    checkbox, say), so a line within half a text height of `stop` is on its row.
    """
    unit = stop.height or TextractResponseParser._FALLBACK_TEXT_HEIGHT
    return line.top < stop.top - unit * 0.5


def _stop_below(doc: TextractResponseParser, anchor: Entry, fragment: str | None) -> Entry | None:
    """The first LINE containing `fragment` below `anchor`, where a `below` value ends."""
    if not fragment:
        return None
    return next(
        (
            e
            for entries in doc.lines.normalized.values()
            for e in sorted(entries, key=lambda e: e.top)
            if e.page == anchor.page
            and e.top > anchor.top
            and (fragment in e.value or fragment.replace(" ", "") in e.value.replace(" ", ""))
        ),
        None,
    )


def _on_row(word: Entry, anchor: Entry, unit: float) -> bool:
    """Whether `word` is on `anchor`'s row: handwriting rides higher than print, so it gets slack."""
    offset = (word.top - anchor.top) / unit
    if word.handwritten:
        return _WORD_VALUE_WINDOWS["after"].above <= offset <= 1.0
    return -0.6 <= offset <= 0.6


def _words_before(
    words: list[Entry],
    anchor: Entry,
    stop: Entry | None,
    used: set[tuple[int, float, float]],
    handwritten_only: bool = False,
) -> list[Entry]:
    """The unused words on `anchor`'s row after its right edge, left to right.

    They end at `stop`, or run to the end of the row when there is none.
    """
    unit = anchor.height or TextractResponseParser._FALLBACK_TEXT_HEIGHT
    start = _after_edge(anchor).left
    between = [
        w
        for w in words
        if w.page == anchor.page
        and normalize_label(w.value)  # not a bare "(" or "/" printed beside the value
        and (w.page, w.left, w.top) not in used
        and (w.handwritten or not handwritten_only)
        and _on_row(w, anchor, unit)
        and w.left >= start - unit * 0.5
        and (stop is None or w.left + w.width <= stop.left + unit * 0.5)
    ]
    return sorted(between, key=lambda w: w.left)


def _nearest_word(
    words: list[Entry],
    anchor: Entry,
    placement: str,
    fmt: str | None,
    used: set[tuple[int, float, float]],
    stop: Entry | None = None,
) -> Entry | None:
    """The unused word shaped like `fmt` that sits where `anchor`'s value belongs.

    A value that follows its label starts after the label's right edge, not its left, so a word
    printed under the label's own text is not mistaken for it.
    """
    if placement == "after":
        anchor = _after_edge(anchor)
    shaped = [
        w
        for w in words
        if (w.page, w.left, w.top) not in used
        and normalize_value(fmt, w.value)[1]
        and (stop is None or w.page != stop.page or w.left + w.width <= stop.left + 0.01)
    ]
    handwritten = [w for w in shaped if w.handwritten]
    return TextractResponseParser.nearest(
        handwritten, anchor, placement, _WORD_VALUE_WINDOWS
    ) or TextractResponseParser.nearest(shaped, anchor, placement, _WORD_VALUE_WINDOWS)
