import pytest

from documentai_api.utils.normalizers import normalize_value


@pytest.mark.parametrize(
    ("value_format", "raw", "expected"),
    [
        ("ssn", "987-65-4321", "987654321"),
        ("phone", "(717) 555-0142", "7175550142"),
        ("phone", "1-717-555-0142", "7175550142"),
        ("date", "04/12/1991", "1991-04-12"),
        ("date", "1991-04-12", "1991-04-12"),
        ("sex", "Female", "F"),
        ("sex", "m", "M"),
        ("money", "$ 2,000", "2000"),
        ("money", "$18.50", "18.50"),
        ("money", "$", ""),
        ("row_number", "1. SNAP", "SNAP"),
        ("row_number", "2.", ""),
        ("row_number", "2.5 tons", "2.5 tons"),
        (None, "anything", "anything"),
    ],
)
def test_normalize_value(value_format, raw, expected):
    assert normalize_value(value_format, raw) == (expected, True)


@pytest.mark.parametrize(
    ("value_format", "raw"),
    [
        ("ssn", "987-65-432"),
        ("phone", "555-0142"),
        ("date", "13/45/2026"),
        ("sex", "X"),
        ("money", "N/A"),
    ],
)
def test_normalize_invalid_keeps_raw(value_format, raw):
    assert normalize_value(value_format, raw) == (raw, False)
