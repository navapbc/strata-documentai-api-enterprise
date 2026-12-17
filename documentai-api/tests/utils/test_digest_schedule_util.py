"""Tests for utils/digest_schedule.py."""

import pytest
from botocore.exceptions import ClientError

from documentai_api.models.settings import UsageDigestSchedule
from documentai_api.utils.digest_schedule import (
    get_digest_schedule,
    put_digest_schedule,
    schedule_param_name,
)

_SSM = "documentai_api.utils.digest_schedule.ssm_service"
_DEFAULT = UsageDigestSchedule(hour=8, timezone="America/New_York")


@pytest.fixture
def ssm_prefix(monkeypatch):
    monkeypatch.setenv("SSM_PREFIX", "/docai/dev")


def test_param_name_none_without_prefix(monkeypatch):
    monkeypatch.delenv("SSM_PREFIX", raising=False)
    assert schedule_param_name() is None


def test_default_without_prefix_does_not_call_ssm(monkeypatch, mocker):
    monkeypatch.delenv("SSM_PREFIX", raising=False)
    mock_get = mocker.patch(f"{_SSM}.get_parameter")
    assert get_digest_schedule() == _DEFAULT
    mock_get.assert_not_called()


def test_default_when_parameter_missing(ssm_prefix, mocker):
    error = ClientError({"Error": {"Code": "ParameterNotFound", "Message": ""}}, "GetParameter")
    mocker.patch(f"{_SSM}.get_parameter", side_effect=error)
    assert get_digest_schedule() == _DEFAULT


@pytest.mark.parametrize(
    "raw", ["not json", "[]", '{"hour": 30, "timezone": "UTC"}', '{"hour": 8, "timezone": "Nope"}']
)
def test_default_when_stored_value_invalid(ssm_prefix, mocker, raw):
    mocker.patch(f"{_SSM}.get_parameter", return_value=raw)
    assert get_digest_schedule() == _DEFAULT


def test_other_ssm_errors_propagate(ssm_prefix, mocker):
    error = ClientError({"Error": {"Code": "AccessDenied", "Message": ""}}, "GetParameter")
    mocker.patch(f"{_SSM}.get_parameter", side_effect=error)
    with pytest.raises(ClientError):
        get_digest_schedule()


def test_put_without_prefix_raises(monkeypatch):
    monkeypatch.delenv("SSM_PREFIX", raising=False)
    with pytest.raises(RuntimeError):
        put_digest_schedule(_DEFAULT)
