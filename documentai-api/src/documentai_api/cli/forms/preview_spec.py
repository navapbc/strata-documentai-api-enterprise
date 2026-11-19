"""CLI to print the response shape a form spec produces, without a PDF.

uv run form preview-spec wh-380-e
uv run form preview-spec wh-380-e --revision 6-2020 --flat
uv run form preview-spec wh-380-e --sections
uv run form preview-spec path/to/spec.yaml --values label
"""

import json
from pathlib import Path
from typing import Annotated

import typer

from documentai_api.mappings.forms.registry import get_form_definition
from documentai_api.mappings.forms.spec_loader import load_revision
from documentai_api.mappings.forms.types import RevisionDefinition
from documentai_api.utils.form_schema import Values, sample_response, sample_response_by_page

app = typer.Typer()


def resolve_revision(form: str, revision: str | None) -> tuple[str, str, RevisionDefinition]:
    """Return (form_id, title, revision) for a registry slug or a path to a spec.yaml."""
    path = Path(form)
    if form.endswith((".yaml", ".yml")) and path.is_file():
        meta, rev = load_revision(path)
        return meta.form_slug, meta.title, rev

    definition = get_form_definition(form)
    if definition is None:
        typer.echo(f"ERROR: form {form!r} not found in the form registry", err=True)
        raise typer.Exit(1)
    by_revision = {r.revision: r for r in definition.revisions}
    if revision is None and len(by_revision) > 1:
        typer.echo(f"ERROR: pick one with --revision: {', '.join(by_revision)}", err=True)
        raise typer.Exit(1)
    chosen = revision if revision is not None else next(iter(by_revision))
    if chosen not in by_revision:
        typer.echo(f"ERROR: no revision {chosen!r}: {', '.join(by_revision)}", err=True)
        raise typer.Exit(1)
    return definition.form_id, definition.title, by_revision[chosen]


@app.command()
def preview_spec(
    form: Annotated[
        str, typer.Argument(help="Form slug in the registry, or a path to a spec file.")
    ],
    revision: Annotated[
        str | None, typer.Option(help="Revision to show; required when the form has several.")
    ] = None,
    flat: Annotated[bool, typer.Option(help="Print flat dotted keys instead of sections.")] = False,
    sections_only: Annotated[
        bool,
        typer.Option("--sections", help="One sections object, as the API returns, not by page."),
    ] = False,
    values: Annotated[
        Values, typer.Option(help="Value for every field: empty, its label, or its schema path.")
    ] = Values.EMPTY,
) -> None:
    """Print the JSON a form spec would produce, by printed page, with keys sorted."""
    form_id, _, rev = resolve_revision(form, revision)

    pages = not sections_only
    if pages:
        by_page, flat_by_page, skipped = sample_response_by_page(rev, values)
        sections, flat_keys = by_page, flat_by_page
    else:
        sections, flat_keys, skipped = sample_response(rev, values)
    for skipped_path in skipped:
        typer.echo(f"WARNING: skipped unparseable path {skipped_path}", err=True)

    if flat:
        typer.echo(json.dumps(flat_keys, indent=2, ensure_ascii=False, sort_keys=True))
    else:
        key = "pages" if pages else "sections"
        body = {"form": form_id, "revision": rev.revision, key: sections}
        typer.echo(json.dumps(body, indent=2, ensure_ascii=False, sort_keys=True))
