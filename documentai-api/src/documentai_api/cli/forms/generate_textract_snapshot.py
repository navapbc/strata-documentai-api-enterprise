"""CLI to run Textract on a blank PDF and save the raw response.

Usage:
    uv run form generate-textract-snapshot path/to/blank.pdf
    uv run form generate-textract-snapshot path/to/blank.pdf --force

The blank PDF must have a config.toml and spec.yaml in the same directory.
Feature types are read from spec.yaml meta.textract_features; they default to
["FORMS", "TABLES"] when the key is absent, matching the deployed pipeline.

Output: textract.json.gz saved next to the PDF.  Pages listed in config.toml
skip_pages are excluded; the page numbers stored inside the file make that safe.

Schema:
    {
      "meta": {"form_slug": ..., "form_name": ..., "revision": ..., "features": [...], "dpi": ...,
               "render_mode": ..., "date": "YYYY-MM-DD"},
      "pages": [{"page": <1-based>, "response": <Textract response>}, ...]
    }
"""

from __future__ import annotations

import datetime
import gzip
import io
import json
import re
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Annotated, Any

import boto3
import pypdfium2 as pdfium
import typer
import yaml
from botocore.exceptions import ClientError

app = typer.Typer()

_DEFAULT_FEATURE_TYPES = ["FORMS", "TABLES"]
_OUTPUT_FILENAME = "textract.json.gz"
_RENDER_DPI = 200
_RENDER_SCALE = _RENDER_DPI / 72
_RENDER_MODE = "grayscale"
_MAX_WORKERS = 4
_THROTTLE_RETRIES = 5
_THROTTLE_BASE_DELAY = 2.0  # seconds; doubles each retry


def _load_config(pdf_path: Path) -> dict[str, Any]:
    config_path = pdf_path.parent / "config.toml"
    if not config_path.exists():
        raise FileNotFoundError(f"config.toml not found at {config_path}")
    with config_path.open("rb") as f:
        return tomllib.load(f)


def _load_feature_types(pdf_path: Path) -> list[str]:
    """Read textract_features from spec.yaml meta, falling back to the default."""
    spec_path = pdf_path.parent / "spec.yaml"
    if not spec_path.exists():
        return list(_DEFAULT_FEATURE_TYPES)
    raw = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    features = (raw or {}).get("meta", {}).get("textract_features")
    return list(features) if features else list(_DEFAULT_FEATURE_TYPES)


def _parse_skip_pages(entries: list[str], total_pages: int) -> set[int]:
    """Parse '3' or '3-5' strings into a 0-based page index set."""
    result: set[int] = set()
    for entry in entries:
        entry = str(entry).strip()
        if re.fullmatch(r"\d+", entry):
            pages = [int(entry)]
        elif re.fullmatch(r"(\d+)-(\d+)", entry):
            start, end = map(int, entry.split("-"))
            if start > end:
                typer.echo(
                    typer.style(
                        f"  WARNING: skip_pages range {entry!r} has start > end, ignored.",
                        fg=typer.colors.YELLOW,
                    )
                )
                continue
            pages = list(range(start, end + 1))
        else:
            typer.echo(
                typer.style(
                    f"  WARNING: skip_pages entry {entry!r} is not valid, ignored.",
                    fg=typer.colors.YELLOW,
                )
            )
            continue
        for p in pages:
            if 1 <= p <= total_pages:
                result.add(p - 1)
            else:
                typer.echo(
                    typer.style(
                        f"  WARNING: skip_pages page {p} out of range (1-{total_pages}), ignored.",
                        fg=typer.colors.YELLOW,
                    )
                )
    return result


def _render_page_png(doc: pdfium.PdfDocument, page_idx: int) -> bytes:
    img = doc[page_idx].render(scale=_RENDER_SCALE, grayscale=True).to_pil()
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _analyze_page_with_retry(
    image_bytes: bytes, client: Any, page_num: int, feature_types: list[str]
) -> dict[str, Any]:
    delay = _THROTTLE_BASE_DELAY
    for attempt in range(_THROTTLE_RETRIES):
        try:
            response: dict[str, Any] = client.analyze_document(
                Document={"Bytes": image_bytes},
                FeatureTypes=feature_types,
            )
            response.pop("ResponseMetadata", None)
            return response
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if (
                code in ("ProvisionedThroughputExceededException", "ThrottlingException")
                and attempt < _THROTTLE_RETRIES - 1
            ):
                typer.echo(
                    typer.style(
                        f"  WARNING: page {page_num} throttled, retrying in {delay:.0f}s (attempt {attempt + 1}/{_THROTTLE_RETRIES})...",
                        fg=typer.colors.YELLOW,
                    )
                )
                time.sleep(delay)
                delay *= 2
                continue
            raise
    raise RuntimeError(f"page {page_num}: exhausted retries")  # unreachable


@app.command()
def main(
    pdf_path: Annotated[Path, typer.Argument(help="Path to the blank PDF.")],
    force: Annotated[
        bool, typer.Option("--force", "-f", help="Overwrite existing output.")
    ] = False,
) -> None:
    """Run Textract on non-skipped pages using the features declared in spec.yaml and save gzipped JSON."""
    if not pdf_path.exists():
        typer.echo(
            typer.style(f"  ERROR: file not found: {pdf_path}", fg=typer.colors.RED), err=True
        )
        raise typer.Exit(1)

    try:
        config = _load_config(pdf_path)
    except FileNotFoundError as e:
        typer.echo(typer.style(f"  ERROR: {e}", fg=typer.colors.RED), err=True)
        raise typer.Exit(1) from None

    feature_types = _load_feature_types(pdf_path)

    output = pdf_path.parent / _OUTPUT_FILENAME
    if output.exists() and not force:
        typer.echo(
            typer.style(
                f"  ERROR: already exists (use --force to overwrite): {output}", fg=typer.colors.RED
            ),
            err=True,
        )
        raise typer.Exit(1)

    doc = pdfium.PdfDocument(str(pdf_path))
    total_pages = len(doc)
    skip_set = _parse_skip_pages(config.get("skip_pages", []), total_pages)
    page_indices = [i for i in range(total_pages) if i not in skip_set]

    typer.echo(f"Form:      {config.get('form_name', config.get('form_slug', '?'))}")
    typer.echo(f"Revision:  {config.get('revision', '?')}")
    typer.echo(
        f"Pages:     {len(page_indices)}/{total_pages} (skipping {sorted(p + 1 for p in skip_set)})"
    )
    typer.echo(f"Output:    {output}")

    # Pre-render on main thread — pdfium is not thread-safe.
    typer.echo("  Rendering pages...")
    page_images: dict[int, bytes] = {i: _render_page_png(doc, i) for i in page_indices}
    if not page_images:
        typer.echo(
            typer.style("  ERROR: all pages are skipped — nothing to send.", fg=typer.colors.RED),
            err=True,
        )
        raise typer.Exit(1)
    sizes_kb = [len(b) / 1024 for b in page_images.values()]
    typer.echo(
        f"  PNG sizes: min={min(sizes_kb):.0f} KB  max={max(sizes_kb):.0f} KB  (Textract limit: 10 240 KB)"
    )
    oversized = [
        i + 1
        for i, b in zip(page_indices, page_images.values(), strict=False)
        if len(b) > 10 * 1024 * 1024
    ]
    if oversized:
        typer.echo(
            typer.style(
                f"  ERROR: pages {oversized} exceed Textract's 10 MB sync limit. Lower _RENDER_DPI.",
                fg=typer.colors.RED,
            ),
            err=True,
        )
        raise typer.Exit(1)

    results: dict[int, dict[str, Any]] = {}
    errors: dict[int, str] = {}
    completed = 0
    t0 = time.time()

    def _process(page_idx: int) -> tuple[int, dict[str, Any]]:
        thread_client = boto3.Session().client("textract")
        return page_idx, _analyze_page_with_retry(
            page_images[page_idx], thread_client, page_idx + 1, feature_types
        )

    with ThreadPoolExecutor(max_workers=_MAX_WORKERS) as executor:
        futures = {executor.submit(_process, i): i for i in page_indices}
        for future in as_completed(futures):
            page_idx = futures[future]
            completed += 1
            try:
                _, response = future.result()
                n_blocks = len(response.get("Blocks", []))
                results[page_idx] = response
                typer.echo(
                    f"  [{completed}/{len(page_indices)}] Page {page_idx + 1}: {n_blocks} blocks ({time.time() - t0:.1f}s)"
                )
            except Exception as e:
                errors[page_idx] = f"{type(e).__name__}: {e}"
                typer.echo(
                    typer.style(
                        f"  [{completed}/{len(page_indices)}] Page {page_idx + 1}: FAILED — {errors[page_idx]}",
                        fg=typer.colors.RED,
                    )
                )

    if errors:
        typer.echo(
            typer.style(
                f"  ERROR: {len(errors)} page(s) failed — not writing output to avoid partial snapshot.",
                fg=typer.colors.RED,
            ),
            err=True,
        )
        raise typer.Exit(1)

    pages = [{"page": i + 1, "response": results[i]} for i in page_indices]
    meta: dict[str, Any] = {
        "form_slug": config.get("form_slug", ""),
        "form_name": config.get("form_name", ""),
        "revision": config.get("revision", ""),
        "features": feature_types,
        "dpi": _RENDER_DPI,
        "render_mode": _RENDER_MODE,
        "date": datetime.date.today().isoformat(),
    }
    payload = json.dumps({"meta": meta, "pages": pages}, separators=(",", ":")).encode()
    with gzip.open(output, "wb") as f:
        f.write(payload)

    elapsed = time.time() - t0
    size_kb = output.stat().st_size / 1024
    typer.echo(
        typer.style(f"Done -> {output} ({size_kb:.1f} KB, {elapsed:.1f}s)", fg=typer.colors.GREEN)
    )


if __name__ == "__main__":
    app()
