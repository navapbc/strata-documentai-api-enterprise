"""Tests for spec_validator: validate_metadata, validate_row_keys."""

from __future__ import annotations

import pytest

from documentai_api.mappings.forms.spec_validator import (
    validate_metadata,
    validate_row_keys,
)

# ---------------------------------------------------------------------------
# validate_metadata
# ---------------------------------------------------------------------------


def test_validate_metadata_minimal():
    meta = validate_metadata("test", {"form_slug": "wh-380-e", "revision": "8-23"})
    assert meta.form_slug == "wh-380-e"
    assert meta.revision == "8-23"
    assert meta.document_type == ""
    assert meta.footer is None
    assert meta.footer_position == "bottom"
    assert meta.options_placement == "after"
    assert meta.circle_position == "before"
    assert meta.value_placement is None
    assert meta.title == ""
    assert meta.textract_features == ["FORMS", "TABLES"]


def test_validate_metadata_full():
    meta = validate_metadata(
        "test",
        {
            "form_slug": "wh-380-e",
            "revision": "8-23",
            "document_type": "PA 600",
            "footer": "Page {n}",
            "footer_position": "bottom",
            "options_placement": "above",
            "circle_position": "after",
            "value_placement": "after",
            "title": "Application for Benefits",
        },
    )
    assert meta.document_type == "PA 600"
    assert meta.footer == "Page {n}"
    assert meta.footer_position == "bottom"
    assert meta.options_placement == "above"
    assert meta.circle_position == "after"
    assert meta.value_placement == "after"
    assert meta.title == "Application for Benefits"


def test_validate_metadata_missing_form_slug():
    with pytest.raises(ValueError, match="missing 'form_slug'"):
        validate_metadata("test", {"revision": "8-23"})


def test_validate_metadata_missing_revision():
    with pytest.raises(ValueError, match="missing 'revision'"):
        validate_metadata("test", {"form_slug": "wh-380-e"})


def test_validate_metadata_footer_without_position():
    with pytest.raises(ValueError, match="missing 'footer_position'"):
        validate_metadata(
            "test", {"form_slug": "wh-380-e", "revision": "8-23", "footer": "Page {n}"}
        )


def test_validate_metadata_invalid_footer_position():
    with pytest.raises(ValueError, match="footer_position must be one of"):
        validate_metadata(
            "test",
            {"form_slug": "wh-380-e", "revision": "8-23", "footer": "p", "footer_position": "left"},
        )


def test_validate_metadata_textract_features():
    meta = validate_metadata(
        "test", {"form_slug": "x", "revision": "1", "textract_features": ["FORMS"]}
    )
    assert meta.textract_features == ["FORMS"]


def test_validate_metadata_textract_features_invalid():
    with pytest.raises(ValueError, match="unknown values"):
        validate_metadata(
            "test", {"form_slug": "x", "revision": "1", "textract_features": ["FORMS", "QUERIES"]}
        )
    # footer_position alone (no footer text) is allowed — no error
    meta = validate_metadata(
        "test", {"form_slug": "wh-380-e", "revision": "8-23", "footer_position": "top"}
    )
    assert meta.footer_position == "top"


# ---------------------------------------------------------------------------
# validate_row_keys
# ---------------------------------------------------------------------------


def test_validate_row_keys_valid():
    fields = {"household.members.0.name": {"label": "Name"}}
    validate_row_keys("test", fields, {"household.members": "name"})


def test_validate_row_keys_undeclared_field():
    fields = {"household.members.0.name": {"label": "Name"}}
    with pytest.raises(ValueError, match="remove_if_missing"):
        validate_row_keys("test", fields, {"household.members": "dob"})


def test_validate_row_keys_empty():
    validate_row_keys("test", {}, {})
