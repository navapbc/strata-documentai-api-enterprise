"""CLI to print the blueprint-style JSON schema a form spec describes, without a PDF.

uv run form generate-blueprint-schema wh-380-e
uv run form generate-blueprint-schema path/to/spec.yaml
"""

import json
from typing import Annotated

import typer

from documentai_api.cli.forms.preview_spec import resolve_revision
from documentai_api.utils.form_schema import build_schema

app = typer.Typer()


@app.command()
def generate_blueprint_schema(
    form: Annotated[
        str, typer.Argument(help="Form slug in the registry, or a path to a spec file.")
    ],
    revision: Annotated[
        str | None, typer.Option(help="Revision to show; required when the form has several.")
    ] = None,
) -> None:
    """Print the blueprint-style JSON schema of a form spec's extraction response."""
    form_id, title, rev = resolve_revision(form, revision)
    description = f"{title or form_id} (revision {rev.revision})"
    schema, skipped = build_schema(form_id, description, rev)
    for skipped_path in skipped:
        typer.echo(f"WARNING: skipped unparseable path {skipped_path}", err=True)
    typer.echo(json.dumps(schema, indent=2, ensure_ascii=False))
