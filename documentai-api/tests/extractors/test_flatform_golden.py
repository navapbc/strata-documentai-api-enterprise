"""Offline checks of extractors/flatform against recorded Textract output.

WH 380 E's flat files have no snapshot: `test_wh_380_e_flat_matches_expected` replays each one and
compares the result to its expected.json.
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from documentai_api.extractors.flatform import match_form_output
from documentai_api.forms.spec.registry import (
    apply_revision,
    get_form_definition,
)

FIXTURES = Path(__file__).parents[1] / "helpers/fixtures/test-documents/standard-forms"


def _blocks(snapshot: Path) -> list[dict[str, Any]]:
    """Flatten a per-page snapshot into one block list, stamping each block with its page."""
    with gzip.open(snapshot, "rb") as f:
        pages = json.loads(f.read())["pages"]
    blocks: list[dict[str, Any]] = []
    for entry in pages:
        for block in entry["response"]["Blocks"]:
            block["Page"] = entry["page"]
            blocks.append(block)
    return blocks


def _extract(form_id: str, revision: str, stem: str) -> dict[str, Any]:
    form = get_form_definition(form_id)
    assert form is not None
    rev = next(r for r in form.revisions if r.revision == revision)
    when = datetime(2026, 1, 1, tzinfo=UTC)
    result = match_form_output(
        apply_revision(form, rev),
        _blocks(FIXTURES / f"{stem}.textract.json.gz"),
        when,
        file_bytes=(FIXTURES / f"{stem}.pdf").read_bytes(),
    )
    body = json.loads(result.body or b"{}")
    return {
        "sections": body["sections"],
        "geometry": body.get("geometry", {}),
        "field_empty_list": sorted(result.field_empty_list or []),
        "field_confidence_scores": result.field_confidence_scores,
    }


WH_380_E = "wh-380-e/6-2020/wh-380-e-6-2020"

# each flat file and the expected.json it is checked against: the phone-photo scan has its own, the
# four flattened fillables share the expected.json of the fillable they were made from
WH_380_E_FLAT_CASES = [
    pytest.param("handwritten-flat", "handwritten", id="handwritten-scan"),
    pytest.param("full-flat", "full", id="full"),
    pytest.param("first-options-flat", "first-options", id="first-options"),
    pytest.param("last-options-flat", "last-options", id="last-options"),
    pytest.param("sparse-flat", "sparse", id="sparse"),
]


def _flatten(sections: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in sections.items():
        if isinstance(value, dict):
            flat.update(_flatten(value, f"{prefix}{key}."))
        else:
            flat[f"{prefix}{key}"] = value
    return flat


def test_wh_380_e_full_flat_geometry_is_stored() -> None:
    """KV-resolved fields have bounding box geometry serialized into the body."""
    geometry = _extract("wh-380-e", "6/2020", f"{WH_380_E}-full-flat")["geometry"]

    assert "section_i_employer.employer_name" in geometry
    box = geometry["section_i_employer.employer_name"]
    assert set(box) == {"left", "top", "width", "height", "page"}
    assert all(isinstance(box[k], float) for k in ("left", "top", "width", "height"))
    assert isinstance(box["page"], int)
    assert box["page"] == 1


def _assert_flat_matches_expected(
    form_id: str, stem: str, expected_file: str, *, revision: str = "6/2020"
) -> None:
    """Every field in the expected.json must match the offline extraction."""
    expected = json.loads((FIXTURES / expected_file).read_text())
    actual = _flatten(_extract(form_id, revision, stem)["sections"])
    mismatches = [
        f"  {path}: expected={value!r}, actual={actual.get(path)!r}"
        for path, value in expected.items()
        # a list is a set of acceptable values (e.g. what is written and what OCR reads)
        if not path.startswith("//")
        and actual.get(path) not in (value if isinstance(value, list) else [value])
    ]
    assert not mismatches, "field mismatches:\n" + "\n".join(mismatches)


@pytest.mark.parametrize(("flat", "expected_name"), WH_380_E_FLAT_CASES)
def test_wh_380_e_flat_matches_expected(flat: str, expected_name: str) -> None:
    """The offline stand-in for the e2e field check."""
    _assert_flat_matches_expected(
        "wh-380-e", f"{WH_380_E}-{flat}", f"{WH_380_E}-{expected_name}.expected.json"
    )


WH_380_F = "wh-380-f/6-2020/wh-380-f-6-2020"

# the Textract output is a deployed e2e run of each flattened fillable. F's flat expected files
# list the radios the fillable one omits (its PDF shares radio names between questions); the
# sparse flat run shares the fillable's.
WH_380_F_FLAT_CASES = [
    pytest.param("full-flat", "full-flat", id="full"),
    pytest.param("first-options-flat", "first-options-flat", id="first-options"),
    pytest.param("last-options-flat", "last-options-flat", id="last-options"),
    pytest.param("sparse-flat", "sparse", id="sparse"),
]


@pytest.mark.parametrize(("flat", "expected_name"), WH_380_F_FLAT_CASES)
def test_wh_380_f_flat_matches_expected(flat: str, expected_name: str) -> None:
    """The offline stand-in for the e2e field check, for WH-380-F."""
    _assert_flat_matches_expected(
        "wh-380-f", f"{WH_380_F}-{flat}", f"{WH_380_F}-{expected_name}.expected.json"
    )
