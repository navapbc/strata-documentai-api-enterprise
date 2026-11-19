"""Footer text normalisation and pattern compilation."""

from __future__ import annotations

import re

SEARCH_LINES = 3  # lines from each page edge to search


def normalize_footer(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace("|", "")).strip()


def build_footer_pattern(footer: str) -> re.Pattern[str]:
    return re.compile(re.escape(normalize_footer(footer)))
