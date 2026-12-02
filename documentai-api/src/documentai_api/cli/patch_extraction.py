"""Rerun extraction locally and patch result.json in S3 — no Lambda invocation needed.

Fetches blocks.json from S3 and reruns match_form_output with the current code. By default it
updates only the geometry key inside result.json, leaving all other fields untouched. With
--values it also replaces the extracted values (`sections`) and the DDB `fieldConfidenceScores`
and `matchedBlueprintFieldEmptyList`: a dev tool, refused in production. Other DDB fields derived
from the values (field counts, below-threshold list, the stored API response) are not recomputed.

Table name, job-id index, region, and input location are read from EnvConfig (i.e. the
.env file), the same values the deployed Lambda uses.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Any

import boto3
import typer

if TYPE_CHECKING:
    from mypy_boto3_dynamodb import DynamoDBClient

from documentai_api.config.env import get_app_config, get_env_config
from documentai_api.extractors.flatform.extractor import match_form_output
from documentai_api.mappings.forms.registry import (
    apply_revision,
    get_form_definition,
    match_revision,
)
from documentai_api.readers.forms import read_form_output
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.utils.s3 import get_bucket_and_key

app = typer.Typer()

_LABEL_WIDTH = 14  # label column width for aligned output


def _echo(label: str, value: str) -> None:
    typer.echo(f"{label:<{_LABEL_WIDTH}}: {value}")


_PRODUCTION_ENVIRONMENTS = frozenset({"prod", "production", "prd"})


def _value_diff(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """One line per field whose value differs between two flattened results."""
    lines = []
    for key in sorted(old.keys() | new.keys()):
        before, after = old.get(key), new.get(key)
        if before != after:
            lines.append(f"  {key}: {before!r} -> {after!r}")
    return lines


_REVISION_SUFFIX = re.compile(r"-\d{1,2}-\d{4}$")


def _form_id_from_matched_type(matched_type: str) -> str:
    """Strip the ``-<month>-<year>`` revision suffix from a matched blueprint type.

    Examples::

        wh-380-f-6-2020   -> wh-380-f
        wh-380-e-6-2020   -> wh-380-e
        ds-5540-09-2019   -> ds-5540
    """
    return _REVISION_SUFFIX.sub("", matched_type)


def _get_item_by_job_id(
    ddb: DynamoDBClient, table: str, index: str, job_id: str
) -> dict[str, Any] | None:
    """Look up a DDB item by jobId, preferring a GSI query over a full scan."""
    expr_vals = {":v": {"S": job_id}}
    try:
        resp = ddb.query(
            TableName=table,
            IndexName=index,
            KeyConditionExpression="jobId = :v",
            ExpressionAttributeValues=expr_vals,
        )
        if resp["Count"]:
            return resp["Items"][0]
    except Exception as exc:
        typer.echo(f"GSI query failed ({exc}), falling back to scan", err=True)

    # Fall back to a full scan if the index doesn't exist or query fails.
    paginator = ddb.get_paginator("scan")
    for page in paginator.paginate(
        TableName=table,
        FilterExpression="jobId = :v",
        ExpressionAttributeValues=expr_vals,
    ):
        if page["Count"]:
            return page["Items"][0]
    return None


def _parse_s3_uri(uri: str) -> tuple[str, str]:
    """Return (bucket, key) from an ``s3://bucket/key`` URI."""
    without_scheme = uri.removeprefix("s3://")
    bucket, _, key = without_scheme.partition("/")
    return bucket, key


def _blocks_key(result_key: str) -> str:
    """Derive the blocks.json key from the result.json key.

    Replaces only the final path component, so the key is correct even if
    ``result.json`` doesn't appear elsewhere in the path.
    """
    parent, _, _ = result_key.rpartition("/")
    return f"{parent}/blocks.json" if parent else "blocks.json"


@app.command()
def main(
    job_id: Annotated[str, typer.Argument(help="jobId of the document to patch")],
    apply: Annotated[
        bool, typer.Option("--apply", help="Write the patch back to S3 (and DDB, with --values)")
    ] = False,
    values: Annotated[
        bool,
        typer.Option(
            "--values",
            help="Also replace extracted values, confidence scores and the empty-field list (dev only)",
        ),
    ] = False,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Skip confirmation prompt")] = False,
    profile: Annotated[str | None, typer.Option("--profile", help="AWS profile name")] = None,
) -> None:
    """Preview or apply a geometry patch for a single document.

    Dry-run (preview only) is the default.  Pass --apply to write to S3.
    """
    cfg = get_env_config()
    if values and get_app_config().environment.lower() in _PRODUCTION_ENVIRONMENTS:
        typer.echo("--values is a dev tool and is refused when ENVIRONMENT is production", err=True)
        raise typer.Exit(1)
    session = boto3.Session(profile_name=profile, region_name=cfg.aws_region)
    ddb: DynamoDBClient = session.client("dynamodb")
    s3 = session.client("s3")

    # --- find DDB item ---
    item = _get_item_by_job_id(
        ddb,
        cfg.document_metadata_table_name,
        cfg.document_metadata_job_id_index_name,
        job_id,
    )
    if item is None:
        typer.echo(f"No item found for jobId={job_id}", err=True)
        raise typer.Exit(1)

    file_name = item[DocumentMetadata.FILE_NAME]["S"]  # same value the Lambda uses as ddb_key
    tenant_id = item.get(DocumentMetadata.TENANT_ID, {}).get("S")
    matched_type = item.get(DocumentMetadata.PRECLASSIFICATION_BLUEPRINT_MATCHED_TYPE, {}).get(
        "S", ""
    )
    form_id = _form_id_from_matched_type(matched_type) if matched_type else ""
    # matched_type suffix is e.g. "6-2020"; revision strings in specs use "6/2020"
    revision_label = (
        matched_type[len(form_id) + 1 :].replace("-", "/", 1)
        if form_id and matched_type != form_id
        else ""
    )

    bucket, result_key = _parse_s3_uri(item[DocumentMetadata.BDA_OUTPUT_S3_URI]["S"])
    blocks_key = _blocks_key(result_key)

    _echo("fileName", file_name)
    _echo("matched_type", matched_type)
    _echo("form_id", form_id)
    _echo("revision hint", revision_label or "(none)")
    _echo("blocks", f"s3://{bucket}/{blocks_key}")
    _echo("result", f"s3://{bucket}/{result_key}")

    # --- fetch blocks, existing result, and source PDF ---
    try:
        blocks = json.loads(s3.get_object(Bucket=bucket, Key=blocks_key)["Body"].read())
    except s3.exceptions.NoSuchKey:
        typer.echo(
            f"No Textract blocks at s3://{bucket}/{blocks_key}.\n"
            "This job was likely extracted from a fillable PDF (AcroForm), which has no "
            "Textract output, so there is nothing to patch. Use a flat-form job.",
            err=True,
        )
        raise typer.Exit(1) from None
    result_json = json.loads(s3.get_object(Bucket=bucket, Key=result_key)["Body"].read())

    file_bytes: bytes | None = None
    try:
        pdf_bucket, pdf_key = get_bucket_and_key(cfg.input_location, tenant_id, file_name)
        file_bytes = s3.get_object(Bucket=pdf_bucket, Key=pdf_key)["Body"].read()
        _echo("pdf", f"s3://{pdf_bucket}/{pdf_key}")
    except Exception as exc:
        typer.echo(
            f"WARNING: could not fetch source PDF ({type(exc).__name__}: {exc}); radio/checkbox geometry will be absent",
            err=True,
        )

    # --- resolve form and revision ---
    form = get_form_definition(form_id)
    if form is None:
        typer.echo(f"Unknown form: {form_id}", err=True)
        raise typer.Exit(1)

    # Prefer the revision recorded in the matched blueprint type; fall back to
    # footer-pattern matching against the document's page lines, then the first revision.
    rev = None
    if revision_label:
        rev = next((r for r in form.revisions if r.revision == revision_label), None)
    if rev is None:
        page_lines = _page_lines_from_blocks(blocks)
        rev = match_revision(form, page_lines) or form.revisions[0]

    _echo("revision", rev.revision)

    # --- run extractor ---
    result = match_form_output(apply_revision(form, rev), blocks, datetime.now(UTC), file_bytes)
    body = json.loads(result.body or b"{}")
    new_geo = body.get("geometry", {})
    _echo("geometry fields", str(len(new_geo)))
    for k in sorted(new_geo):
        g = new_geo[k]
        typer.echo(f"  page={g['page']} top={g['top']:.4f}  {k}")

    # --- validate: every new geometry key must exist in the stored fields ---
    stored_fields = set(read_form_output(result_json).field_values)
    unknown = sorted(set(new_geo) - stored_fields)
    if unknown:
        typer.echo(f"WARNING: geometry keys not in stored sections: {unknown}", err=True)

    old_scores = item.get(DocumentMetadata.FIELD_CONFIDENCE_SCORES, {}).get("S", "[]")
    old_empty = item.get(DocumentMetadata.BDA_MATCHED_BLUEPRINT_FIELD_EMPTY_LIST, {}).get("S", "[]")
    if values:
        diff = _value_diff(
            read_form_output(result_json).field_values, read_form_output(body).field_values
        )
        _echo("changed values", str(len(diff)))
        for line in diff:
            typer.echo(line)

    if not apply:
        typer.echo("\n(dry run) pass --apply to write to S3")
        return

    if not yes:
        typer.confirm(f"Overwrite s3://{bucket}/{result_key}?", abort=True)

    # --- write backup then patch ---
    bak_key = result_key + ".bak"
    s3.copy_object(Bucket=bucket, CopySource={"Bucket": bucket, "Key": result_key}, Key=bak_key)
    _echo("Backup written", f"s3://{bucket}/{bak_key}")

    result_json["geometry"] = new_geo
    if values:
        result_json["sections"] = body["sections"]
        # DDB has no backup file: keep the old scores next to the S3 backup
        old_ddb = {"fieldConfidenceScores": old_scores, "matchedBlueprintFieldEmptyList": old_empty}
        ddb_bak_key = result_key + ".ddb.bak.json"
        s3.put_object(Bucket=bucket, Key=ddb_bak_key, Body=json.dumps(old_ddb).encode())
        _echo("DDB backup", f"s3://{bucket}/{ddb_bak_key}")
        ddb.update_item(
            TableName=cfg.document_metadata_table_name,
            Key={DocumentMetadata.FILE_NAME: {"S": file_name}},
            UpdateExpression=(
                f"SET {DocumentMetadata.FIELD_CONFIDENCE_SCORES} = :scores, "
                f"{DocumentMetadata.BDA_MATCHED_BLUEPRINT_FIELD_EMPTY_LIST} = :empty"
            ),
            ExpressionAttributeValues={
                ":scores": {"S": json.dumps(result.field_confidence_scores)},
                ":empty": {"S": json.dumps(result.field_empty_list or [])},
            },
        )
        _echo("Patched DDB", f"{cfg.document_metadata_table_name} ({file_name})")
    s3.put_object(
        Bucket=bucket,
        Key=result_key,
        Body=json.dumps(result_json).encode(),
        ContentType="application/json",
    )
    _echo("Patched", f"s3://{bucket}/{result_key}")


def _page_lines_from_blocks(blocks: list[dict]) -> list[list[str]]:  # type: ignore[type-arg]
    """Extract per-page line text from raw Textract blocks for revision matching."""
    pages: dict[int, list[str]] = {}
    for b in blocks:
        if b.get("BlockType") == "LINE" and b.get("Text", "").strip():
            page = b.get("Page", 1)
            pages.setdefault(page, []).append(b["Text"].strip())
    return [pages[p] for p in sorted(pages)]


if __name__ == "__main__":
    app()
