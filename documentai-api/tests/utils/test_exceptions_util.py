"""Tests for utils/exceptions.py."""

from botocore.exceptions import ClientError

from documentai_api.utils.exceptions import is_retryable


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": ""}}, "op")


def test_throttling_is_retryable():
    assert is_retryable(_client_error("ThrottlingException")) is True


def test_service_unavailable_is_retryable():
    assert is_retryable(_client_error("ServiceUnavailableException")) is True


def test_validation_error_is_not_retryable():
    assert is_retryable(_client_error("ValidationException")) is False


def test_non_client_error_is_not_retryable():
    assert is_retryable(RuntimeError("boom")) is False
