"""String manipulation utilities."""

import re


def consolidate_whitespace(text: str) -> str:
    """Replace runs of whitespace with a single space."""
    return re.sub(r"\s+", " ", text)


def remove_punct(text: str) -> str:
    """Remove all non-word, non-whitespace characters."""
    return re.sub(r"[^\w\s]", "", text)


def normalize_label(text: str) -> str:
    """Lowercase, remove punctuation, and collapse whitespace."""
    return consolidate_whitespace(remove_punct(text.lower())).strip()


def snake_to_camel(snake_str: str) -> str:
    """Convert snake_case to camelCase."""
    components = snake_str.split("_")
    return components[0].lower() + "".join(word.capitalize() for word in components[1:])


def camel_to_snake(name: str) -> str:
    """Convert camelCase to snake_case."""
    name = re.sub("(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub("([a-z0-9])([A-Z])", r"\1_\2", name).lower()
