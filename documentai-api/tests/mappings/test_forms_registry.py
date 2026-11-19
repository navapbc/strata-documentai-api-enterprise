"""Verify the default form registry resolves to the real forms directory."""

from documentai_api.mappings.forms.registry import (
    _PRODUCTION_FORMS_DIR,
    get_registry,
)


def test_production_registry_finds_known_forms():
    forms = get_registry(_PRODUCTION_FORMS_DIR)
    assert "wh-380-e" in forms


def test_wh_380_e_requests_only_forms_feature():
    """wh-380-e has no tables, so its spec declares [FORMS] and the union must stay [FORMS]."""
    forms = get_registry(_PRODUCTION_FORMS_DIR)
    assert forms["wh-380-e"].form_textract_features == ["FORMS"]


def test_registry_is_empty_for_directory_without_specs(tmp_path):
    """A forms directory with no spec.yaml files yields an empty registry, not an error."""
    assert get_registry(tmp_path) == {}
