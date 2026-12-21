"""Tests for utils/athena.py."""

import pytest

from documentai_api.utils.athena import _parse_map, get_query_results


def test_parse_map_handles_text_rendering():
    raw = "{m#a#b#in=1000, m#a#b#out=100, m#c#d#in=7.68E-5}"
    assert _parse_map(raw) == {
        "m#a#b#in": "1000",
        "m#a#b#out": "100",
        "m#c#d#in": "7.68E-5",
    }
    assert _parse_map("{}") == {}
    assert _parse_map("") == {}


def test_get_query_results_parses_map_column(mocker):
    """Map columns are parsed from Athena's text rendering into dicts."""
    mocker.patch(
        "documentai_api.utils.athena.AWSClientFactory.get_athena_client"
    ).return_value = _mock_athena_client(
        mocker,
        col_info=[
            {"Name": "by_model", "Type": "map"},
            {"Name": "total", "Type": "bigint"},
        ],
        rows=[
            ["{a#b=10, a#c=2}", "12"],
        ],
    )

    results = get_query_results("exec-id")

    assert results == [{"by_model": {"a#b": "10", "a#c": "2"}, "total": "12"}]


def test_get_query_results_raises_on_failure(mocker):
    client = mocker.MagicMock()
    client.get_query_execution.return_value = {
        "QueryExecution": {"Status": {"State": "FAILED", "StateChangeReason": "syntax error"}}
    }
    mocker.patch(
        "documentai_api.utils.athena.AWSClientFactory.get_athena_client"
    ).return_value = client

    with pytest.raises(RuntimeError, match="syntax error"):
        get_query_results("exec-id")


def _mock_athena_client(mocker, col_info, rows):
    client = mocker.MagicMock()
    client.get_query_execution.return_value = {"QueryExecution": {"Status": {"State": "SUCCEEDED"}}}
    page = {
        "ResultSet": {
            "ResultSetMetadata": {"ColumnInfo": col_info},
            "Rows": [
                # header row (skipped)
                {"Data": [{"VarCharValue": c["Name"]} for c in col_info]},
                *[{"Data": [{"VarCharValue": v} for v in row]} for row in rows],
            ],
        }
    }
    client.get_paginator.return_value.paginate.return_value = [page]
    return client
