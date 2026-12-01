"""Tests for /v1/admin/settings/notification-emails."""

import pytest
from botocore.exceptions import ClientError

from tests.helpers.fixtures.claims import SUPER_ADMIN_CLAIMS, TENANT_ADMIN_CLAIMS, override_jwt

SETTINGS_URL = "/v1/admin/settings/notification-emails"


@pytest.fixture(autouse=True)
def notification_emails_param(monkeypatch):
    monkeypatch.setenv("ADMIN_NOTIFICATION_EMAILS_PARAM", "/docai/dev/admin-notification-emails")


##############################################################################
# Authorization
##############################################################################


def test_unauthenticated_returns_401(api_client):
    response = api_client.get(SETTINGS_URL)
    assert response.status_code == 401


def test_tenant_admin_cannot_access(api_client):
    override_jwt(TENANT_ADMIN_CLAIMS)
    response = api_client.get(SETTINGS_URL)
    assert response.status_code == 403


##############################################################################
# GET
##############################################################################


def test_get_returns_empty_list_when_param_not_found(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    error = ClientError({"Error": {"Code": "ParameterNotFound", "Message": ""}}, "GetParameter")
    mocker.patch("documentai_api.routers.settings.ssm_service.get_parameter", side_effect=error)

    response = api_client.get(SETTINGS_URL)

    assert response.status_code == 200
    assert response.json()["emails"] == []


def test_get_returns_parsed_email_list(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.settings.ssm_service.get_parameter",
        return_value="ops@example.com, admin@example.com",
    )

    response = api_client.get(SETTINGS_URL)

    assert response.status_code == 200
    assert response.json()["emails"] == ["ops@example.com", "admin@example.com"]


##############################################################################
# PUT
##############################################################################


def test_put_saves_and_returns_emails(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mock_put = mocker.patch("documentai_api.routers.settings.ssm_service.put_parameter")

    response = api_client.put(
        SETTINGS_URL, json={"emails": ["ops@example.com", "admin@example.com"]}
    )

    assert response.status_code == 200
    assert response.json()["emails"] == ["ops@example.com", "admin@example.com"]
    mock_put.assert_called_once_with(
        "/docai/dev/admin-notification-emails", "ops@example.com,admin@example.com"
    )


def test_put_rejects_invalid_email(api_client):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.put(SETTINGS_URL, json={"emails": ["not-an-email"]})
    assert response.status_code == 422


def test_put_empty_list_deletes_parameter(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mock_put = mocker.patch("documentai_api.routers.settings.ssm_service.put_parameter")
    mock_delete = mocker.patch("documentai_api.routers.settings.ssm_service.delete_parameter")

    response = api_client.put(SETTINGS_URL, json={"emails": []})

    assert response.status_code == 200
    assert response.json()["emails"] == []
    mock_delete.assert_called_once_with("/docai/dev/admin-notification-emails")
    mock_put.assert_not_called()


def test_put_returns_500_when_delete_fails(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.settings.ssm_service.delete_parameter",
        side_effect=RuntimeError("boom"),
    )

    response = api_client.put(SETTINGS_URL, json={"emails": []})

    assert response.status_code == 500
