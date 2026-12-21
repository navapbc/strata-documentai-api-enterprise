"""Tests for utils/cloudwatch.py."""

from documentai_api.utils.cloudwatch import emit_reaper_stale_records_metric


def test_emit_reaper_stale_records_metric(mocker):
    mock_put = mocker.patch("documentai_api.utils.cloudwatch.put_metric_data")
    emit_reaper_stale_records_metric(7)
    mock_put.assert_called_once_with("DocumentAI/DocumentReaper", "StaleRecordsFound", 7)


def test_emit_reaper_stale_records_metric_zero(mocker):
    mock_put = mocker.patch("documentai_api.utils.cloudwatch.put_metric_data")
    emit_reaper_stale_records_metric(0)
    mock_put.assert_called_once_with("DocumentAI/DocumentReaper", "StaleRecordsFound", 0)
