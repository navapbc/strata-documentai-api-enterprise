"""Value normalizers for standard form fields.

Each normalizer takes a raw string and returns a cleaned string, or None if the
value cannot be parsed into the expected format.  All normalizers are registered
in NORMALIZERS and selected by the `format` key in a field's YAML mapping.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from functools import lru_cache


def _digits(value: str, length: int) -> str | None:
    digits = re.sub(r"\D", "", value)
    return digits if len(digits) == length else None


def normalize_ssn(value: str) -> str | None:
    return _digits(value, 9)


def normalize_phone(value: str) -> str | None:
    digits = re.sub(r"\D", "", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]

    return digits if len(digits) == 10 else None


# longest accepted format is "%m/%d/%Y" (10 characters)
_MAX_DATE_LENGTH = 10


@lru_cache(maxsize=4096)
def normalize_date(value: str) -> str | None:
    """Cached: nearby-label matching tests every word on the page against this, once per field."""
    text = re.sub(r"\s+", "", value)
    # most words aren't dates; skip the four strptime attempts (each failure raises)
    if len(text) > _MAX_DATE_LENGTH or not any(c.isdigit() for c in text):
        return None
    for fmt in ("%m/%d/%Y", "%m-%d-%Y", "%Y-%m-%d", "%m/%d/%y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue

    return None


def normalize_sex(value: str) -> str | None:
    _sex = {"m": "M", "male": "M", "f": "F", "female": "F"}
    return _sex.get(value.strip().lower())


def normalize_row_number(value: str) -> str | None:
    """Drop a printed row number: "1. SNAP" -> "SNAP", and a row number alone ("2.") -> ""."""
    return re.sub(r"^\s*\d+[.)](?:\s+|$)", "", value).strip()


def normalize_money(value: str) -> str | None:
    """A dollar amount as a plain number: "$ 2,000" -> "2000"; a lone "$" -> ""; text -> None."""
    number = re.sub(r"[$,\s]", "", value)
    if not number:
        return ""
    return number if re.fullmatch(r"\d+(\.\d+)?", number) else None


NORMALIZERS: dict[str, Callable[[str], str | None]] = {
    "ssn": normalize_ssn,
    "phone": normalize_phone,
    "date": normalize_date,
    "sex": normalize_sex,
    "row_number": normalize_row_number,
    "money": normalize_money,
}


def normalize_value(value_format: str | None, value: str) -> tuple[str, bool]:
    """Return (value, ok). Unknown or missing formats pass through as ok."""
    normalizer = NORMALIZERS.get(value_format or "")
    if normalizer is None or not value:
        return value, True

    normalized = normalizer(value)
    return (value, False) if normalized is None else (normalized, True)
