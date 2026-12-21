"""Tests for utils/sqs.py."""

import pytest

from documentai_api.utils.sqs import enqueue_ocr_mapping_message

_MODULE = "documentai_api.utils.sqs"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("OCR_MAPPING_QUEUE_URL", "https://sqs/ocr-queue")


def test_returns_false_when_queue_url_not_configured(monkeypatch, mocker):
    monkeypatch.delenv("OCR_MAPPING_QUEUE_URL", raising=False)
    mock_send = mocker.patch(f"{_MODULE}.sqs_service.send_message")

    result = enqueue_ocr_mapping_message("key", "w2", "s3://bucket/key", "tenant", None)

    assert result is False
    mock_send.assert_not_called()


def test_returns_true_and_sends_when_configured(mocker):
    mock_send = mocker.patch(f"{_MODULE}.sqs_service.send_message")

    result = enqueue_ocr_mapping_message("key", "w2", "s3://bucket/key", "tenant", "batch-1")

    assert result is True
    mock_send.assert_called_once()
    args = mock_send.call_args.args
    assert args[0] == "https://sqs/ocr-queue"
    assert "w2" in args[1]
    assert "s3://bucket/key" in args[1]


def test_propagates_send_failure(mocker):
    mocker.patch(f"{_MODULE}.sqs_service.send_message", side_effect=RuntimeError("SQS down"))

    with pytest.raises(RuntimeError, match="SQS down"):
        enqueue_ocr_mapping_message("key", "w2", "s3://bucket/key", "tenant", None)
