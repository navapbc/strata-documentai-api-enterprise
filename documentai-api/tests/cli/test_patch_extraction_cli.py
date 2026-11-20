"""Tests for patch_extraction CLI helpers."""

import pytest
from typer.testing import CliRunner

from documentai_api.cli.patch_extraction import (
    _blocks_key,
    _form_id_from_matched_type,
    _parse_s3_uri,
    app,
)

runner = CliRunner()


def test_help():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "--apply" in result.output


@pytest.mark.parametrize(
    ("matched_type", "expected"),
    [
        ("wh-380-f-6-2020", "wh-380-f"),
        ("wh-380-e-6-2020", "wh-380-e"),
        ("ds-5540-09-2019", "ds-5540"),
        # no revision suffix — returned as-is
        ("sample-form", "sample-form"),
    ],
)
def test_form_id_from_matched_type(matched_type, expected):
    assert _form_id_from_matched_type(matched_type) == expected


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("s3://my-bucket/some/key.json", ("my-bucket", "some/key.json")),
        ("s3://bucket/key", ("bucket", "key")),
    ],
)
def test_parse_s3_uri(uri, expected):
    assert _parse_s3_uri(uri) == expected


@pytest.mark.parametrize(
    ("result_key", "expected"),
    [
        (
            "processed/tenant/file.pdf/textract/result.json",
            "processed/tenant/file.pdf/textract/blocks.json",
        ),
        # result.json appears in the middle of the path — only the last component is replaced
        ("result.json/textract/result.json", "result.json/textract/blocks.json"),
        # no parent directory
        ("result.json", "blocks.json"),
    ],
)
def test_blocks_key(result_key, expected):
    assert _blocks_key(result_key) == expected
