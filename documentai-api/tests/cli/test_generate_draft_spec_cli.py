"""Round-trip test: generate a draft spec.yaml from the wh-380-e blank PDF, then load it."""

from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from documentai_api.cli.forms.generate_draft_spec import app
from documentai_api.mappings.forms.spec_parser import load_spec_parser

runner = CliRunner()

_FORM_DIR = Path(__file__).parents[2] / "src/documentai_api/forms/definitions/wh-380-e/6-2020"

pytestmark = pytest.mark.skipif(
    not (_FORM_DIR / "blank.pdf").exists(),
    reason="wh-380-e blank.pdf not present",
)


def _generate() -> tuple[dict[str, Any], dict[str, Any]]:
    result = runner.invoke(app, [str(_FORM_DIR / "blank.pdf"), "--dry-run"])
    assert result.exit_code == 0, result.output
    yaml_text = result.output
    meta_start = yaml_text.find("meta:")
    assert meta_start >= 0, "no meta: block in output"
    return load_spec_parser(yaml_text[meta_start:], "wh-380-e/6-2020/spec.yaml")


@pytest.fixture(scope="module")
def generated():
    return _generate()


def test_meta(generated):
    meta, _ = generated
    assert meta["form_slug"] == "wh-380-e"
    assert meta["revision"] == "6/2020"
    assert meta["document_type"] == "wh-380-e-6-2020"
    assert "footer" in meta


def test_sections_present(generated):
    _, data = generated
    field_keys = [k for k in data if k.endswith("._fields")]
    # one ._fields entry per page of the form (4 pages)
    assert len(field_keys) >= 4


def test_all_sections_have_page(generated):
    _, data = generated
    field_keys = [k for k in data if k.endswith("._fields")]
    for key in field_keys:
        entry = data[key]
        assert "_page" in entry, f"{key} missing _page"


def test_known_text_field(generated):
    _, data = generated
    fields = data["page_1._fields"]
    assert fields["employer_name"]["label"] == "Employer name"
    assert fields["employer_name"]["acroform"] == "Employer name"
    assert fields["_page"] == 1


def test_no_duplicate_field_paths(generated):
    _, data = generated
    all_paths = [
        f"{key[: -len('._fields')]}.{slug}"
        for key, entry in data.items()
        if key.endswith("._fields")
        for slug in entry
        if not slug.startswith("_")
    ]
    assert len(all_paths) == len(set(all_paths)), "duplicate field paths in generated spec"


def test_generated_spec_loads_with_every_field_described(tmp_path):
    """The generator's output must pass the loader, which requires a description on every field."""
    from documentai_api.mappings.forms.spec_loader import load_revision

    result = runner.invoke(app, [str(_FORM_DIR / "blank.pdf"), "--dry-run"])
    assert result.exit_code == 0, result.output
    spec = tmp_path / "spec.yaml"
    spec.write_text(result.output[result.output.index("meta:") :])

    _, revision = load_revision(spec)

    assert revision.fields
    assert all(f.description for f in revision.fields)
