"""CLI to dump AcroForm extractor output for fillable PDFs.

Prints the sections JSON for each fillable PDF so it can be used as the basis for
.expected.json files:

    uv run form dump-acroform-fields wh-380-e
    uv run form dump-acroform-fields wh-380-e --fixtures-dir path/to/fixtures
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from documentai_api.extractors.acroform import extract_acroform
from documentai_api.mappings.forms.registry import get_form_definition

app = typer.Typer()

_DEFAULT_FIXTURES_DIR = (
    Path(__file__).resolve().parents[4] / "tests/helpers/fixtures/test-documents/standard-forms"
)


@app.command()
def dump(
    form_id: Annotated[str, typer.Argument(help="Form category slug to resolve revisions from.")],
    fixtures_dir: Annotated[
        Path, typer.Option(help="Directory searched recursively for fillable PDFs.")
    ] = _DEFAULT_FIXTURES_DIR,
    pattern: Annotated[
        str, typer.Option(help="Glob matching the fillable PDFs.")
    ] = "*-fillable.pdf",
) -> None:
    """Print the extracted sections for each fillable PDF under the fixtures directory."""
    form = get_form_definition(form_id)
    if not form:
        typer.echo(f"ERROR: form {form_id!r} not found in the form registry", err=True)
        raise typer.Exit(1)

    for pdf_path in sorted(fixtures_dir.rglob(pattern)):
        result = extract_acroform(form, pdf_path.read_bytes(), datetime.now(UTC))
        if result is None:
            typer.echo(f"\n{pdf_path.name}: no AcroForm fields found (flat PDF?)")
            continue

        output = json.loads(result.body or b"{}")

        typer.echo(f"\n{'=' * 60}")
        typer.echo(str(pdf_path.relative_to(fixtures_dir)))
        typer.echo(json.dumps(output.get("sections", {}), indent=2))


if __name__ == "__main__":
    app()
