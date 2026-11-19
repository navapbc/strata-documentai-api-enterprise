"""Offline AcroForm extraction checks for WH-380-E (June 2020).

Each fixture is the blank form filled from intended values; its .expected.json is written from
those same values, not from the extractor's output. Run one variant against every field so a
renamed AcroForm key, a changed radio state or a bad format shows up as a mismatch.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from documentai_api.extractors.acroform import extract_acroform
from documentai_api.mappings.forms.registry import get_form_definition

FIXTURES = (
    Path(__file__).parent.parent / "helpers/fixtures/test-documents/standard-forms/wh-380-e/6-2020"
)
VARIANTS = ["full", "first-options", "last-options", "sparse"]
SIGNATURE_PATH = "part_c_essential_job_functions.provider_signature"


def _flatten(sections: dict[str, Any]) -> dict[str, Any]:
    return {f"{sec}.{key}": val for sec, fields in sections.items() for key, val in fields.items()}


@pytest.mark.parametrize("variant", VARIANTS)
def test_acroform_extraction_matches_expected(variant):
    form = get_form_definition("wh-380-e")
    assert form is not None

    pdf = (FIXTURES / f"wh-380-e-6-2020-{variant}-fillable.pdf").read_bytes()
    expected = json.loads((FIXTURES / f"wh-380-e-6-2020-{variant}.expected.json").read_text())

    result = extract_acroform(form, pdf, datetime.now(UTC))

    assert result is not None
    assert result.body is not None
    body = json.loads(result.body)
    assert body["form"] == "wh-380-e"
    actual = _flatten(body["sections"])
    # A /Sig field holds a signature dictionary, so its value is not comparable text.
    # Whether it is present says whether the form is signed; see the signature test.
    actual.pop(SIGNATURE_PATH, None)
    assert actual == expected


@pytest.mark.parametrize(("variant", "signed"), [("full", True), ("sparse", False)])
def test_provider_signature_presence_marks_a_signed_form(variant, signed):
    """Only the signed copy yields a signature value; its content is a raw dictionary, not text."""
    form = get_form_definition("wh-380-e")
    assert form is not None
    pdf = (FIXTURES / f"wh-380-e-6-2020-{variant}-fillable.pdf").read_bytes()

    result = extract_acroform(form, pdf, datetime.now(UTC))

    assert result is not None
    assert result.body is not None
    actual = _flatten(json.loads(result.body)["sections"])
    assert (SIGNATURE_PATH in actual) is signed


def test_every_radio_option_is_exercised_by_a_fixture():
    """Between the fixtures, each radio option is read back at least once."""
    form = get_form_definition("wh-380-e")
    assert form is not None
    seen: set[tuple[str, str]] = set()
    for variant in VARIANTS:
        expected = json.loads((FIXTURES / f"wh-380-e-6-2020-{variant}.expected.json").read_text())
        seen.update((path, str(value)) for path, value in expected.items())

    missing = [
        f"{path}={option.value}"
        for path, radio in form.revisions[0].radios.items()
        for option in radio.options
        if (path, option.value) not in seen
    ]
    assert not missing, f"radio options with no fixture coverage: {missing}"
