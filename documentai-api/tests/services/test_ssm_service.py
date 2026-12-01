"""Tests for the SSM service."""

from unittest.mock import MagicMock

from pytest_mock import MockerFixture

from documentai_api.services import ssm as ssm_service


class ParameterNotFoundError(Exception):
    pass


def _mock_client(mocker: MockerFixture) -> MagicMock:
    client = MagicMock()
    client.exceptions.ParameterNotFound = ParameterNotFoundError
    mocker.patch("documentai_api.services.ssm.AWSClientFactory.get_ssm_client", return_value=client)
    return client


def test_delete_parameter_calls_ssm(mocker):
    client = _mock_client(mocker)

    ssm_service.delete_parameter("/docai/dev/param")

    client.delete_parameter.assert_called_once_with(Name="/docai/dev/param")


def test_delete_parameter_ignores_not_found(mocker):
    client = _mock_client(mocker)
    client.delete_parameter.side_effect = ParameterNotFoundError()

    ssm_service.delete_parameter("/docai/dev/param")
