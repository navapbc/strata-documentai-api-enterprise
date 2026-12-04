"""Validation of spec YAML structure and metadata.

Checks required meta keys, footer configuration, header bracket style,
and remove_if_missing key references before field registration.
"""

from __future__ import annotations

from typing import Any

from documentai_api.constants.forms import REMOVE_IF_MISSING_KEY
from documentai_api.forms.spec.types import (
    FOOTER_POSITIONS,
    TEXTRACT_FEATURES,
    KeyPhraseGroup,
    SpecMetadata,
)
from documentai_api.utils.form_output import parse_path


def validate_metadata(spec_name: str, meta: dict[str, Any]) -> SpecMetadata:
    """Raise if required meta keys are missing or footer configuration is invalid, then return a SpecMetadata."""
    for key in ("form_slug", "revision"):
        if not meta.get(key):
            raise ValueError(f"{spec_name}: [meta] is missing {key!r}")

    footer = meta.get("footer")
    footer_position = meta.get("footer_position")

    if footer and not footer_position:
        raise ValueError(f"{spec_name}: [meta] has 'footer' but is missing 'footer_position'")

    if footer_position and footer_position not in FOOTER_POSITIONS:
        raise ValueError(
            f"{spec_name}: footer_position must be one of {FOOTER_POSITIONS}, got {footer_position!r}"
        )

    raw_features = meta.get("textract_features")
    if raw_features is not None:
        invalid = [f for f in raw_features if f not in TEXTRACT_FEATURES]
        if invalid:
            raise ValueError(
                f"{spec_name}: textract_features contains unknown values {invalid}; "
                f"must be from {TEXTRACT_FEATURES}"
            )
        textract_features = list(raw_features)
    else:
        from documentai_api.forms.spec.types import _DEFAULT_TEXTRACT_FEATURES

        textract_features = list(_DEFAULT_TEXTRACT_FEATURES)

    raw_phrases = meta.get("key_phrases")
    key_phrases: list[KeyPhraseGroup] = []
    if raw_phrases is not None:
        if not isinstance(raw_phrases, list):
            raise ValueError(f"{spec_name}: [meta] key_phrases must be a list")

        for item in raw_phrases:
            if not isinstance(item, dict) or "page" not in item or "phrases" not in item:
                raise ValueError(
                    f"{spec_name}: [meta] each key_phrases entry must have 'page' and 'phrases'"
                )

            if not isinstance(item["phrases"], list) or not all(
                isinstance(p, str) for p in item["phrases"]
            ):
                raise ValueError(
                    f"{spec_name}: [meta] key_phrases[page={item['page']}].phrases must be a list of strings"
                )

            key_phrases.append(
                KeyPhraseGroup(page=int(item["page"]), phrases=list(item["phrases"]))
            )

    return SpecMetadata(
        form_slug=str(meta["form_slug"]),
        revision=str(meta["revision"]),
        document_type=str(meta["document_type"]) if meta.get("document_type") else "",
        footer=footer,
        footer_position=footer_position or "bottom",
        options_placement=meta.get("options_placement", "after"),
        circle_position=meta.get("circle_position", "before"),
        value_placement=meta.get("value_placement"),
        title=str(meta.get("title", "")),
        textract_features=textract_features,
        key_phrases=key_phrases,
    )


def validate_row_keys(spec_name: str, fields: dict[str, Any], row_keys: dict[str, str]) -> None:
    """Raise if any remove_if_missing key is not a declared field of its repeat table."""
    declared_fields = {
        (p.section, p.chain, p.field)
        for schema_path in fields
        if (p := parse_path(schema_path)) is not None
    }
    for table, key in row_keys.items():
        section, _, chain = table.partition(".")
        if (section, tuple(chain.split(".")), key) not in declared_fields:
            raise ValueError(
                f"{spec_name}: {table}: {REMOVE_IF_MISSING_KEY} {key!r} "
                f"is not a field of that repeat"
            )
