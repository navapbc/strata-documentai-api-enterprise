from typing import Any

from documentai_api.utils.textract_response_parser import TextractResponseParser

_H = 0.01


def _word(text: str, left: float, top: float, n: int) -> dict[str, Any]:
    return {
        "Id": f"w{n}",
        "BlockType": "WORD",
        "Text": text,
        "Page": 1,
        "Geometry": {"BoundingBox": {"Left": left, "Top": top, "Width": 0.04, "Height": _H}},
    }


def _parser(*rows: tuple[float, list[tuple[str, float]]]) -> TextractResponseParser:
    blocks = [
        _word(text, left, top, n) for n, (top, words) in enumerate(rows) for text, left in words
    ]
    return TextractResponseParser(blocks)


def test_find_phrase_follows_a_label_wrapped_over_lines():
    parser = _parser(
        (0.10, [("Is", 0.06), ("anyone", 0.12), ("in", 0.18)]),
        (0.115, [("your", 0.06), ("household?", 0.12)]),
    )
    (hit,) = parser.find_phrase("Is anyone in your household?")
    assert (hit.value, hit.top) == ("household?", 0.115)


def test_find_phrase_skips_a_neighbouring_cell_interleaved_in_reading_order():
    # Textract reads "Michael Goulart" (left cell, line 2) between the wrapped "years" and "old?"
    parser = _parser(
        (0.10, [("Under", 0.40), ("2", 0.45), ("years", 0.50)]),
        (0.115, [("Michael", 0.06), ("Goulart", 0.12)]),
        (0.115, [("old?", 0.40)]),
    )
    (hit,) = parser.find_phrase("Under 2 years old?")
    assert hit.value == "old?"


def test_find_phrase_ignores_a_word_in_a_far_column():
    parser = _parser(
        (0.10, [("Under", 0.40), ("2", 0.45), ("years", 0.50)]),
        (0.115, [("old?", 0.84)]),  # belongs to a cell on the right, not to this label
    )
    assert parser.find_phrase("Under 2 years old?") == []


def test_find_phrase_counts_the_lookahead_from_the_last_matched_word():
    long_label = " ".join(f"w{i}" for i in range(60))
    parser = _parser((0.10, [(f"w{i}", 0.01 + 0.05 * i) for i in range(60)]))
    assert len(parser.find_phrase(long_label)) == 1


def test_line_start_moves_the_anchor_to_the_left_edge_of_its_line():
    parser = _parser(
        (0.10, [("than", 0.06), ("one", 0.11), ("month?", 0.16)]),
        (0.10, [("far", 0.70)]),  # another column on the same row
    )
    (hit,) = parser.find_phrase("one month?")
    assert parser.line_start(hit).left == 0.06
