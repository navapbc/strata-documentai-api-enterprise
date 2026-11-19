"""Smoke tests: every form subcommand is reachable via the entry point."""

import pytest
from typer.testing import CliRunner

from documentai_api.cli.forms import app

runner = CliRunner()


@pytest.mark.parametrize(
    "command",
    [
        "generate-textract-snapshot",
        "dump-acroform-fields",
        "generate-draft-spec",
        "preview-spec",
        "generate-blueprint-schema",
    ],
)
def test_subcommand_help(command):
    result = runner.invoke(app, [command, "--help"])
    assert result.exit_code == 0, result.output
    assert command in result.output


def test_preview_spec_real_form():
    result = runner.invoke(app, ["preview-spec", "wh-380-e", "--sections"])
    assert result.exit_code == 0, result.output
    import json

    body = json.loads(result.output)
    assert body["form"] == "wh-380-e"
    assert len(body["sections"]) > 0
