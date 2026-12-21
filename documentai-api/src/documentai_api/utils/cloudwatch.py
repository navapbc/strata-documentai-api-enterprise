"""CloudWatch utilities."""

from documentai_api.services.cloudwatch import put_metric_data


def emit_reaper_stale_records_metric(count: int) -> None:
    """Publish the number of stale records found by the document reaper."""
    put_metric_data("DocumentAI/DocumentReaper", "StaleRecordsFound", count)
