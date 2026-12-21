"""Athena query utilities."""

import re
import time
from typing import Any

from documentai_api.constants.metrics import ATHENA_QUERY_TIMEOUT_SECONDS, AthenaQueryStatus
from documentai_api.logging import get_logger
from documentai_api.services.aws_client_factory import AWSClientFactory

logger = get_logger(__name__)

_ATHENA_MAP_ENTRY = re.compile(r"([^{},=\s][^{},=]*)=([^{},]*)(?:,\s*|\})")


def _parse_map(raw: str) -> dict[str, str]:
    """Parse Athena's text rendering of a map column, e.g. "{a#b=10, a#c=2}"."""
    return dict(_ATHENA_MAP_ENTRY.findall(raw + "}")) if raw else {}


def execute_query(query: str, database_name: str, workgroup_name: str) -> str:
    """Start an Athena query and return the execution ID."""
    athena = AWSClientFactory.get_athena_client()
    response = athena.start_query_execution(
        QueryString=query,
        QueryExecutionContext={"Database": database_name},
        WorkGroup=workgroup_name,
    )
    return response["QueryExecutionId"]


def get_query_results(execution_id: str) -> list[dict[str, Any]]:
    """Wait for an Athena query to complete and return its rows as dicts.

    Map columns are parsed from Athena's text rendering into dicts.
    Raises RuntimeError if the query times out or fails.
    """
    athena = AWSClientFactory.get_athena_client()

    status = ""
    for _ in range(ATHENA_QUERY_TIMEOUT_SECONDS):
        status_resp = athena.get_query_execution(QueryExecutionId=execution_id)
        status = status_resp["QueryExecution"]["Status"]["State"]
        if AthenaQueryStatus.is_final(status):
            break
        time.sleep(1)
    else:
        raise RuntimeError(
            f"Athena query {execution_id} did not complete within {ATHENA_QUERY_TIMEOUT_SECONDS}s"
        )

    if status != AthenaQueryStatus.SUCCEEDED:
        reason = status_resp["QueryExecution"]["Status"].get("StateChangeReason", "")
        raise RuntimeError(f"Athena query failed ({status}): {reason}")

    results = []
    paginator = athena.get_paginator("get_query_results")
    for page in paginator.paginate(QueryExecutionId=execution_id):
        col_info = page["ResultSet"]["ResultSetMetadata"]["ColumnInfo"]
        columns = [(col["Name"], col.get("Type", "")) for col in col_info]
        for row in page["ResultSet"]["Rows"][1:]:
            record = {}
            for i, (name, col_type) in enumerate(columns):
                raw = row["Data"][i].get("VarCharValue", "")
                record[name] = _parse_map(raw) if col_type == "map" else raw
            results.append(record)

    return results
