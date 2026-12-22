#!/usr/bin/env python3
r"""BDA vs Textract on the WH-380-E and WH-380-F flat fixtures.

Textract is replayed offline from the recorded `.textract.json.gz` snapshots through the same
`match_form_output` the form-result processor runs, with the PDF passed in so radios are read by
pixel density as in production. BDA runs live with one blueprint per form built from the same
`spec.yaml`. Both are scored against the fixtures' `*.expected.json`.

Usage (from documentai-api/):

    uv run ../docs/documentai-api/bda-standard-forms-benchmark/run_benchmark.py --skip-bda

    uv run ../docs/documentai-api/bda-standard-forms-benchmark/run_benchmark.py \
        --bucket <input bucket> \
        --profile-arn arn:aws:bedrock:us-east-1:<account>:data-automation-profile/us.data-automation-v1 \
        --aws-profile <profile>

Writes docs/documentai-api/bda-standard-forms-benchmark/results.json.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from documentai_api.constants.processing import TextractOperation
from documentai_api.extractors.flatform import match_form_output
from documentai_api.forms.spec.registry import apply_revision, get_form_definition
from documentai_api.forms.spec.types import FormDefinition
from documentai_api.utils.extraction_compare_client import (
    APPROX_SIMILARITY_THRESHOLD,
    ICON_APPROX,
    ICON_EXACT,
    ICON_MISS,
)
from documentai_api.utils.extraction_compare_client import normalize_value as compare_normalize
from documentai_api.utils.form_schema import build_schema
from documentai_api.utils.llm_cost import compute_bda_cost, compute_textract_cost
from documentai_api.utils.normalizers import normalize_value

##############################################################################
# Fixtures
##############################################################################

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "documentai-api/tests/helpers/fixtures/test-documents/standard-forms"
RESULTS_FILE = Path(__file__).resolve().parent / "results.json"

REVISION = "6/2020"
WH_380_E = "wh-380-e/6-2020/wh-380-e-6-2020"
WH_380_F = "wh-380-f/6-2020/wh-380-f-6-2020"


@dataclass(frozen=True)
class Case:
    form_id: str
    stem: str  # fixture path without extension
    expected: str  # expected.json path without extension
    handwritten: bool = False


# Flat copies only: fillable PDFs never reach Textract in production (their AcroForm fields are
# read inline), so they say nothing about Textract vs BDA. Pairs match test_flatform_golden.py.
CASES = [
    Case("wh-380-e", f"{WH_380_E}-full-flat", f"{WH_380_E}-full"),
    Case("wh-380-e", f"{WH_380_E}-first-options-flat", f"{WH_380_E}-first-options"),
    Case("wh-380-e", f"{WH_380_E}-last-options-flat", f"{WH_380_E}-last-options"),
    Case("wh-380-e", f"{WH_380_E}-sparse-flat", f"{WH_380_E}-sparse"),
    Case("wh-380-e", f"{WH_380_E}-handwritten-flat", f"{WH_380_E}-handwritten", handwritten=True),
    Case("wh-380-f", f"{WH_380_F}-full-flat", f"{WH_380_F}-full-flat"),
    Case("wh-380-f", f"{WH_380_F}-first-options-flat", f"{WH_380_F}-first-options-flat"),
    Case("wh-380-f", f"{WH_380_F}-last-options-flat", f"{WH_380_F}-last-options-flat"),
    Case("wh-380-f", f"{WH_380_F}-sparse-flat", f"{WH_380_F}-sparse"),
]

# what an unmarked checkbox or blank field comes back as
EMPTY_VALUES = {"", "false"}


def _form(form_id: str) -> FormDefinition:
    form = get_form_definition(form_id)
    if form is None:
        raise SystemExit(f"{form_id} is not in the form registry")
    rev = next((r for r in form.revisions if r.revision == REVISION), None)
    if rev is None:
        raise SystemExit(f"{form_id} has no revision {REVISION}")
    return apply_revision(form, rev)


def _expected(case: Case) -> dict[str, list[str]]:
    """{path: acceptable values}; the first value is what is written on the page."""
    raw = json.loads((FIXTURES / f"{case.expected}.expected.json").read_text())
    return {k: v if isinstance(v, list) else [v] for k, v in raw.items() if not k.startswith("//")}


def _flatten(node: Any, prefix: str = "") -> dict[str, str]:
    """Nested sections -> {"section.field": value}; list rows get "[i]"."""
    flat: dict[str, str] = {}
    if isinstance(node, dict):
        for key, value in node.items():
            flat.update(_flatten(value, f"{prefix}.{key}" if prefix else key))
    elif isinstance(node, list):
        for i, value in enumerate(node):
            flat.update(_flatten(value, f"{prefix}[{i}]"))
    elif node is not None:
        flat[prefix] = str(node)
    return flat


##############################################################################
# Scoring
##############################################################################


# drawn signatures: no expected.json records them (the handwritten one says so), so neither side is
# scored on them
UNSCORED_FIELDS = {"provider_signature"}


def _unscored(path: str) -> bool:
    return path.rsplit(".", 1)[-1] in UNSCORED_FIELDS


def _grade(expected: str, got: str, approx: bool) -> str:
    """extraction-compare's icon for one value: exact, approximate (text only), or a miss.

    Same normalizer and similarity threshold as its `match_icon`, which can't be called directly:
    it reads an expected "N/A" as "no ground truth", and these forms have "N/A" written in them.
    """
    if not got:
        return ICON_MISS
    e, g = compare_normalize(expected), compare_normalize(got)
    if e == g:
        return ICON_EXACT
    if approx and SequenceMatcher(None, e, g).ratio() >= APPROX_SIMILARITY_THRESHOLD:
        return ICON_APPROX
    return ICON_MISS


def _score(
    form: FormDefinition, actual: dict[str, str], expected: dict[str, list[str]]
) -> dict[str, Any]:
    """Grade one extraction against what is written on the page (the first expected value).

    The alternates expected.json lists for the golden tests (Textract's OCR reading) are not
    used. An extra is a value in a field expected.json leaves out: blank or unmarked on the page.
    """
    by_kind: dict[str, dict[str, int]] = {}
    misses = []
    for path, acceptable in expected.items():
        if _unscored(path):
            continue
        kind = form.types.get(path, "text")
        got = actual.get(path, "")
        grade = _grade(acceptable[0], got, approx=kind == "text")
        counts = by_kind.setdefault(kind, {"total": 0, "exact": 0, "approx": 0})
        counts["total"] += 1
        counts["exact"] += grade == ICON_EXACT
        counts["approx"] += grade == ICON_APPROX
        if grade != ICON_EXACT:
            misses.append({"path": path, "expected": acceptable[0], "actual": got, "grade": grade})
    extras = [
        {"path": path, "actual": value}
        for path, value in sorted(actual.items())
        if path not in expected and not _unscored(path) and value not in EMPTY_VALUES
    ]
    return {"by_kind": by_kind, "misses": misses, "extras": extras}


def _totals(scores: list[dict[str, Any]], kind: str | None = None) -> dict[str, Any]:
    """exact_pct counts ✅; match_pct counts ✅ and 🟡, like extraction-compare's Equiv+Approx."""
    total = exact = approx = extras = 0
    for score in scores:
        for k, counts in score["by_kind"].items():
            if kind in (None, k):
                total += counts["total"]
                exact += counts["exact"]
                approx += counts["approx"]
        extras += len(score["extras"]) if kind is None else 0
    out: dict[str, Any] = {
        "fields": total,
        "exact_pct": round(100 * exact / total, 1) if total else None,
        "match_pct": round(100 * (exact + approx) / total, 1) if total else None,
    }
    if kind is None:
        out["extras"] = extras
    return out


##############################################################################
# Textract (offline, from snapshots)
##############################################################################


def _snapshot_blocks(case: Case) -> tuple[list[dict[str, Any]], int]:
    """(blocks stamped with their page, page count) from the recorded per-page snapshot."""
    with gzip.open(FIXTURES / f"{case.stem}.textract.json.gz", "rb") as f:
        pages = json.loads(f.read())["pages"]
    blocks = []
    for entry in pages:
        for block in entry["response"]["Blocks"]:
            block["Page"] = entry["page"]
            blocks.append(block)
    return blocks, len(pages)


def _run_textract(case: Case, form: FormDefinition) -> tuple[dict[str, str], int]:
    blocks, pages = _snapshot_blocks(case)
    result = match_form_output(
        form,
        blocks,
        datetime.now(UTC),
        file_bytes=(FIXTURES / f"{case.stem}.pdf").read_bytes(),
    )
    body = json.loads(result.body or b"{}")
    return _flatten(body.get("sections", {})), pages


##############################################################################
# BDA (live)
##############################################################################

# where a live run puts its uploads and BDA output, and what its blueprints and projects are
# named; --cleanup removes everything under both
S3_PREFIX = "benchmark/bda/"
NAME_PREFIX = "benchmark-"

# The document part of the dev project's standard output (infra/environments/dev/main.tf).
# CreateDataAutomationProject requires one; the benchmark only reads the custom output.
STANDARD_OUTPUT = {
    "document": {
        "extraction": {
            "granularity": {"types": ["PAGE"]},
            "boundingBox": {"state": "ENABLED"},
        },
        "outputFormat": {
            "textFormat": {"types": ["PLAIN_TEXT"]},
            "additionalFileFormat": {"state": "DISABLED"},
        },
    }
}


def blueprint_schema(form: FormDefinition) -> dict[str, Any]:
    """build_schema's output with each section moved into `definitions` and referenced by `$ref`.

    Deployed custom blueprints (infra/document-types) nest objects that way. WH-380 sections hold
    only leaf fields, so one level is all this handles.
    """
    rev = next(r for r in form.revisions if r.revision == REVISION)
    schema, skipped = build_schema(form.form_id, f"{form.title} (revision {REVISION})", rev)
    if skipped:
        raise SystemExit(f"{form.form_id}: unparseable paths {skipped}")
    for section, node in list(schema["properties"].items()):
        if node.get("type") != "object":
            continue
        if any(leaf.get("type") != "string" for leaf in node["properties"].values()):
            raise SystemExit(f"{form.form_id}.{section}: nested groups or tables not supported")
        schema["definitions"][section] = {"properties": node["properties"]}
        schema["properties"][section] = {"$ref": f"#/definitions/{section}"}
    return schema


def _benchmark_resources(bda: Any, kind: str) -> dict[str, str]:
    """{name: ARN} of the account's benchmark blueprints or projects (`kind`)."""
    operation = "list_blueprints" if kind == "blueprint" else "list_data_automation_projects"
    return {
        item[f"{kind}Name"]: str(item[f"{kind}Arn"])
        for page in bda.get_paginator(operation).paginate(resourceOwner="ACCOUNT")
        for item in page.get(f"{kind}s", [])
        if item.get(f"{kind}Name", "").startswith(NAME_PREFIX)
    }


def _get_or_create_project(bda: Any, form: FormDefinition) -> str:
    """One blueprint and one project per form, named by a hash of the schema.

    A changed spec gets new resources instead of silently reusing a stale blueprint, and each
    project holds only its own form's blueprint so BDA has nothing to misclassify.
    """
    schema = blueprint_schema(form)
    digest = hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()[:8]
    name = f"{NAME_PREFIX}{form.form_id}-{digest}"

    blueprint_arn = _benchmark_resources(bda, "blueprint").get(name)
    if blueprint_arn is None:
        blueprint_arn = bda.create_blueprint(
            blueprintName=name, type="DOCUMENT", blueprintStage="LIVE", schema=json.dumps(schema)
        )["blueprint"]["blueprintArn"]
        print(f"  created blueprint {name}")

    project_arn = _benchmark_resources(bda, "project").get(name)
    if project_arn is None:
        project_arn = bda.create_data_automation_project(
            projectName=name,
            projectStage="LIVE",
            standardOutputConfiguration=STANDARD_OUTPUT,
            customOutputConfiguration={
                "blueprints": [{"blueprintArn": blueprint_arn, "blueprintStage": "LIVE"}]
            },
        )["projectArn"]
        print(f"  created project {name}")

    while (
        status := bda.get_data_automation_project(projectArn=project_arn)["project"]["status"]
    ) == "IN_PROGRESS":
        time.sleep(2)
    if status != "COMPLETED":
        raise SystemExit(f"project {name} is {status}")
    print(f"  {form.form_id}: project {name}")
    return str(project_arn)


def _s3_json(s3: Any, uri: str) -> dict[str, Any]:
    bucket, _, key = uri.removeprefix("s3://").partition("/")
    data: dict[str, Any] = json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
    return data


def _run_bda(
    clients: dict[str, Any],
    args: argparse.Namespace,
    project_arn: str,
    case: Case,
    form: FormDefinition,
    run_id: str,
) -> dict[str, Any]:
    """Upload, invoke, wait and read one fixture. Returns values plus status and timing."""
    s3, runtime = clients["s3"], clients["runtime"]
    name = Path(case.stem).name
    input_key = f"{S3_PREFIX}{run_id}/input/{name}.pdf"
    s3.upload_file(str(FIXTURES / f"{case.stem}.pdf"), args.bucket, input_key)

    started = time.monotonic()
    invocation_arn = runtime.invoke_data_automation_async(
        dataAutomationProfileArn=args.profile_arn,
        dataAutomationConfiguration={"dataAutomationProjectArn": project_arn, "stage": "LIVE"},
        inputConfiguration={"s3Uri": f"s3://{args.bucket}/{input_key}"},
        outputConfiguration={"s3Uri": f"s3://{args.bucket}/{S3_PREFIX}{run_id}/output/{name}"},
    )["invocationArn"]

    deadline = started + args.timeout
    status: dict[str, Any] = {"status": "Timeout"}
    while time.monotonic() < deadline:
        status = runtime.get_data_automation_status(invocationArn=invocation_arn)
        if status["status"] not in ("Created", "InProgress"):
            break
        time.sleep(3)
    out: dict[str, Any] = {
        "status": status["status"],
        "latency_s": round(time.monotonic() - started, 1),
        "job_duration_s": status.get("jobDurationInSeconds"),
        "values": {},
    }
    if status["status"] != "Success":
        out["error"] = status.get("errorMessage")
        return out

    # GetDataAutomationStatus points at job_metadata.json, which lists each segment's output
    metadata = _s3_json(s3, status["outputConfiguration"]["s3Uri"])
    segments = [
        seg for meta in metadata.get("output_metadata", []) for seg in meta["segment_metadata"]
    ]
    custom = [seg["custom_output_path"] for seg in segments if "custom_output_path" in seg]
    if not custom:
        out["status"] = "NoBlueprintMatch"
        return out
    if len(segments) > 1:
        print(f"    note: {len(segments)} segments, scoring the first")
    result = _s3_json(s3, custom[0])
    # name and confidence only: the ARN carries the account ID and results.json is checked in
    matched = result.get("matched_blueprint", {})
    out["matched_blueprint"] = {k: matched.get(k) for k in ("name", "confidence")}

    # the format normalizers (dates, phones) the Textract path applies; not normalize_field_value,
    # whose AcroForm value maps would turn a checkbox's "true" into "/On"
    for path, value in _flatten(result.get("inference_result", {})).items():
        out["values"][path] = normalize_value(form.formats.get(path), value)[0]
    return out


##############################################################################
# Cleanup
##############################################################################


def _cleanup(args: argparse.Namespace) -> None:
    """Delete what live runs leave in the account, after a y/N prompt. results.json is kept.

    S3 objects first, then projects, then blueprints: a blueprint can't be deleted while a
    project still uses it, and project deletion can take a moment to settle.
    """
    from botocore.exceptions import ClientError

    clients = _bda_clients(args)
    s3, bda = clients["s3"], clients["bda"]
    objects = [
        obj
        for page in s3.get_paginator("list_objects_v2").paginate(
            Bucket=args.bucket, Prefix=S3_PREFIX
        )
        for obj in page.get("Contents", [])
    ]
    projects = _benchmark_resources(bda, "project")
    blueprints = _benchmark_resources(bda, "blueprint")

    size_mb = sum(obj["Size"] for obj in objects) / 1_000_000
    print(f"s3://{args.bucket}/{S3_PREFIX}: {len(objects)} objects, {size_mb:.1f} MB")
    for kind, found in (("project", projects), ("blueprint", blueprints)):
        print(f"{kind}s: {', '.join(sorted(found)) or 'none'}")
    if not (objects or projects or blueprints):
        print("nothing to delete")
        return
    try:
        answer = input("Delete all of the above? This cannot be undone. [y/N] ")
    except EOFError:
        answer = ""
    if answer.strip().lower() != "y":
        print("nothing deleted")
        return

    for i in range(0, len(objects), 1000):  # delete_objects takes at most 1000 keys
        batch = [{"Key": obj["Key"]} for obj in objects[i : i + 1000]]
        errors = s3.delete_objects(
            Bucket=args.bucket, Delete={"Objects": batch, "Quiet": True}
        ).get("Errors", [])
        if errors:
            raise SystemExit(f"S3 delete failed for {len(errors)} objects: {errors[0]}")
    print(f"deleted {len(objects)} objects")

    for name, arn in projects.items():
        bda.delete_data_automation_project(projectArn=arn)
        print(f"deleted project {name}")

    for name, arn in blueprints.items():
        deadline = time.monotonic() + 60
        while True:
            try:
                bda.delete_blueprint(blueprintArn=arn)
                break
            except ClientError as e:
                # still referenced by a project that is being deleted
                if e.response["Error"]["Code"] != "ValidationException":
                    raise
                if time.monotonic() > deadline:
                    raise SystemExit(f"blueprint {name} is still in use: {e}") from e
                time.sleep(3)
        print(f"deleted blueprint {name}")


##############################################################################
# Main
##############################################################################


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--skip-bda", action="store_true", help="score Textract only, offline")
    parser.add_argument("--table", action="store_true", help="print the tables from results.json")
    parser.add_argument(
        "--regrade", action="store_true", help="re-score results.json from its stored values"
    )
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="delete the S3 objects, projects and blueprints live runs leave behind (asks first)",
    )
    parser.add_argument("--bucket", help="existing S3 bucket for BDA input and output")
    parser.add_argument("--profile-arn", help="BDA data automation profile ARN")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--aws-profile", help="AWS named profile")
    parser.add_argument("--timeout", type=int, default=600, help="seconds to wait per BDA job")
    args = parser.parse_args()
    offline = args.skip_bda or args.table or args.regrade
    if args.cleanup and not args.bucket:
        parser.error("--cleanup needs --bucket")
    if not (offline or args.cleanup) and not (args.bucket and args.profile_arn):
        parser.error("--bucket and --profile-arn are required unless --skip-bda")
    return args


def _bda_clients(args: argparse.Namespace) -> dict[str, Any]:
    import boto3  # only needed for live runs

    session = boto3.Session(profile_name=args.aws_profile, region_name=args.region)
    return {
        "s3": session.client("s3"),
        "bda": session.client("bedrock-data-automation"),
        "runtime": session.client("bedrock-data-automation-runtime"),
    }


def _pct(score: dict[str, Any]) -> str:
    t = _totals([score])
    return f"{t['match_pct']}%" if t["match_pct"] is not None else "-"


def document_table(cases: list[dict[str, Any]]) -> str:
    """One markdown row per fixture, laid out like extraction-compare's Document Summary."""
    headers = [
        "Document",
        "Pages",
        "Fields",
        "Textract Match",
        "BDA Match",
        "Match Delta",
        "Textract Extras",
        "BDA Extras",
        "Textract Cost",
        "BDA Cost",
        "BDA Duration",
    ]
    rows = []
    for c in cases:
        tx, bda = c["textract"], c.get("bda")
        tx_pct = _totals([tx["score"]])["match_pct"]
        bda_pct = _totals([bda["score"]])["match_pct"] if bda else None
        delta = "-"
        if bda_pct is not None and tx_pct is not None:
            delta = "0%" if bda_pct == tx_pct else f"{bda_pct - tx_pct:+.1f}%"
        rows.append(
            [
                _doc_label(c),
                str(c["pages"]),
                str(c["expected_fields"]),
                f"{tx_pct}%",
                f"{bda_pct}%" if bda_pct is not None else "-",
                delta,
                str(len(tx["score"]["extras"])),
                str(len(bda["score"]["extras"])) if bda else "-",
                f"${tx['cost_usd']:.2f}",
                f"${bda['cost_usd']:.2f}" if bda else "-",
                f"{bda['latency_s']}s" if bda else "-",
            ]
        )
    return _md_table(headers, rows)


def field_table(cases: list[dict[str, Any]]) -> str:
    """Every field either side did not get exactly, with extraction-compare's icons."""
    rows = []
    for c in (c for c in cases if "bda" in c):
        sides = [c["textract"]["score"], c["bda"]["score"]]
        expected = {m["path"]: m["expected"] for s in sides for m in s["misses"]}
        # a miss carries its grade; an extra is always wrong; anything else was exact
        got = [
            {m["path"]: (m["grade"], m["actual"]) for m in s["misses"]}
            | {e["path"]: (ICON_MISS, e["actual"]) for e in s["extras"]}
            for s in sides
        ]
        for path in sorted(set(got[0]) | set(got[1])):
            want = expected.get(path, "")
            cells = [g.get(path, (ICON_EXACT, want)) for g in got]
            rows.append(
                [
                    _doc_label(c),
                    f"`{path.split('.', 1)[1]}`",
                    want or "(blank)",
                    *(f"{icon} {value or '(blank)'}" for icon, value in cells),
                ]
            )
    return _md_table(["Document", "Field", "Expected", "Textract", "BDA"], rows)


def _doc_label(case: dict[str, Any]) -> str:
    doc = case["fixture"].removeprefix(f"{case['form']}-6-2020-").removesuffix("-flat")
    return f"{case['form'].upper()} {doc}"


def _md_table(headers: list[str], rows: list[list[str]]) -> str:
    lines = [headers, ["---"] * len(headers), *rows]
    return "\n".join("| " + " | ".join(line) + " |" for line in lines)


def _side(cases: list[dict[str, Any]], key: str) -> dict[str, Any]:
    rows = [c for c in cases if key in c]
    scores = [c[key]["score"] for c in rows]
    out: dict[str, Any] = {
        "overall": _totals(scores),
        "text": _totals(scores, "text"),
        "checkbox": _totals(scores, "checkbox"),
        "radio": _totals(scores, "radio"),
        "handwritten": _totals([c[key]["score"] for c in rows if c["handwritten"]]),
        "printed": _totals([c[key]["score"] for c in rows if not c["handwritten"]]),
        "cost_usd": round(sum(c[key]["cost_usd"] for c in rows), 4),
    }
    latencies = [c[key]["latency_s"] for c in rows if c[key].get("status") == "Success"]
    if latencies:
        out["avg_latency_s"] = round(sum(latencies) / len(latencies), 1)
    return out


def _summary(cases: list[dict[str, Any]], run_id: str) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "run_id": run_id,
        "revision": REVISION,
        "fixtures": len(cases),
        "pages": sum(c["pages"] for c in cases),
    }
    for key in ("textract", "bda"):
        if any(key in c for c in cases):
            summary[key] = _side(cases, key)
    return summary


def _write(cases: list[dict[str, Any]], run_id: str) -> None:
    summary = _summary(cases, run_id)
    print("\n" + json.dumps(summary, indent=2))
    print("\n" + document_table(cases))
    if "bda" in summary:
        print("\n" + field_table(cases))
    RESULTS_FILE.write_text(json.dumps({"summary": summary, "cases": cases}, indent=2) + "\n")
    print(f"\nwrote {RESULTS_FILE}")


def _regrade() -> None:
    """Re-score results.json from the values it stores, without running either service again."""
    results = json.loads(RESULTS_FILE.read_text())
    cases_by_name = {Path(case.stem).name: case for case in CASES}
    for c in results["cases"]:
        case = cases_by_name[c["fixture"]]
        form, expected = _form(case.form_id), _expected(case)
        for key in ("textract", "bda"):
            if key in c:
                c[key]["score"] = _score(form, c[key]["values"], expected)
    _write(results["cases"], results["summary"]["run_id"])


def main() -> None:
    args = _parse_args()
    if args.table:
        cases = json.loads(RESULTS_FILE.read_text())["cases"]
        print(document_table(cases) + "\n\n" + field_table(cases))
        return
    if args.regrade:
        _regrade()
        return
    if args.cleanup:
        _cleanup(args)
        return
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    forms = {case.form_id: _form(case.form_id) for case in CASES}

    clients: dict[str, Any] = {}
    projects: dict[str, str] = {}
    if not args.skip_bda:
        clients = _bda_clients(args)
        print("BDA blueprints and projects:")
        for form_id, form in forms.items():
            projects[form_id] = _get_or_create_project(clients["bda"], form)

    cases = []
    for case in CASES:
        form = forms[case.form_id]
        expected = _expected(case)
        name = Path(case.stem).name
        print(f"\n{name} ({len(expected)} expected fields)")

        tx_values, pages = _run_textract(case, form)
        tx_score = _score(form, tx_values, expected)
        print(f"  textract: {_pct(tx_score)} match")

        entry: dict[str, Any] = {
            "fixture": name,
            "form": case.form_id,
            "handwritten": case.handwritten,
            "pages": pages,
            "expected_fields": len(expected),
            "textract": {
                "values": tx_values,
                "score": tx_score,
                "cost_usd": compute_textract_cost(pages, TextractOperation.ANALYZE_DOCUMENT_FORMS),
            },
        }
        if not args.skip_bda:
            bda = _run_bda(clients, args, projects[case.form_id], case, form, run_id)
            bda_score = _score(form, bda["values"], expected)
            entry["bda"] = {
                **bda,
                "score": bda_score,
                "cost_usd": compute_bda_cost(pages, is_custom=True),
            }
            print(f"  bda:      {_pct(bda_score)} match, {bda['status']}, {bda['latency_s']}s")
        cases.append(entry)

    _write(cases, run_id)


if __name__ == "__main__":
    main()
