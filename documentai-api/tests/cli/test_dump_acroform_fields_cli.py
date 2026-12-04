"""Functional test for form dump-acroform-fields against real fixture PDFs."""

import json
from pathlib import Path

from typer.testing import CliRunner

from documentai_api.cli.forms.dump_acroform_fields import app

runner = CliRunner()

_FIXTURES_DIR = Path(__file__).parents[1] / "helpers/fixtures/test-documents/standard-forms"


def test_dump_acroform_fields_wh_380_e():
    result = runner.invoke(
        app,
        ["wh-380-e", "--fixtures-dir", str(_FIXTURES_DIR)],
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output

    # output contains at least one separator block
    assert "=" * 10 in result.output

    # every JSON block parses and has at least one section with content
    found_nonempty = False
    for chunk in result.output.split("=" * 60):
        chunk = chunk.strip()
        if not chunk:
            continue

        # first line is the filename, rest is JSON
        lines = chunk.splitlines()
        json_text = "\n".join(lines[1:]).strip()
        if not json_text:
            continue

        sections = json.loads(json_text)
        if any(sections.values()):
            found_nonempty = True

    assert found_nonempty, "expected at least one fillable PDF with non-empty sections"


def test_dump_acroform_fields_unknown_form():
    result = runner.invoke(app, ["no-such-form", "--fixtures-dir", str(_FIXTURES_DIR)])
    assert result.exit_code == 1
