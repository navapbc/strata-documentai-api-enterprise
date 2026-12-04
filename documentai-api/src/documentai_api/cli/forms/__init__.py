"""Unified CLI for standard form developer tools."""

import typer

from documentai_api.cli.forms import (
    dump_acroform_fields,
    generate_blueprint_schema,
    generate_draft_spec,
    generate_textract_snapshot,
    preview_spec,
)

app = typer.Typer(help="Standard form developer tools.")

app.command("generate-textract-snapshot")(generate_textract_snapshot.main)
app.command("dump-acroform-fields")(dump_acroform_fields.dump)
app.command("generate-draft-spec")(generate_draft_spec.main)
app.command("preview-spec")(preview_spec.preview_spec)
app.command("generate-blueprint-schema")(generate_blueprint_schema.generate_blueprint_schema)

if __name__ == "__main__":
    app()
