"""Tests for /v1/admin/settings/notification-emails."""

import pytest
from botocore.exceptions import ClientError

from tests.helpers.fixtures.claims import SUPER_ADMIN_CLAIMS, TENANT_ADMIN_CLAIMS, override_jwt

SETTINGS_URL = "/v1/admin/settings/notification-emails"


@pytest.fixture(autouse=True)
def notification_emails_param(monkeypatch):
    monkeypatch.setenv("ADMIN_NOTIFICATION_EMAILS_PARAM", "/docai/dev/admin-notification-emails")


@pytest.fixture(autouse=True)
def existing_emails(mocker):
    """Default: no stored recipients. Tests override get_parameter to set a prior list."""
    error = ClientError({"Error": {"Code": "ParameterNotFound", "Message": ""}}, "GetParameter")
    return mocker.patch(
        "documentai_api.routers.admin_settings.ssm_service.get_parameter", side_effect=error
    )


@pytest.fixture(autouse=True)
def mock_removed_email(mocker):
    return mocker.patch(
        "documentai_api.routers.admin_settings.send_recipient_removed_email", return_value="sent"
    )


@pytest.fixture(autouse=True)
def mock_added_email(mocker):
    return mocker.patch(
        "documentai_api.routers.admin_settings.send_recipient_added_email", return_value="sent"
    )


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
    mocker.patch(
        "documentai_api.routers.admin_settings.ssm_service.get_parameter", side_effect=error
    )

    response = api_client.get(SETTINGS_URL)

    assert response.status_code == 200
    assert response.json()["emails"] == []


def test_get_returns_parsed_email_list(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings.ssm_service.get_parameter",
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
    mock_put = mocker.patch("documentai_api.routers.admin_settings.ssm_service.put_parameter")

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
    mock_put = mocker.patch("documentai_api.routers.admin_settings.ssm_service.put_parameter")
    mock_delete = mocker.patch("documentai_api.routers.admin_settings.ssm_service.delete_parameter")

    response = api_client.put(SETTINGS_URL, json={"emails": []})

    assert response.status_code == 200
    assert response.json()["emails"] == []
    mock_delete.assert_called_once_with("/docai/dev/admin-notification-emails")
    mock_put.assert_not_called()


def test_put_returns_500_when_delete_fails(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings.ssm_service.delete_parameter",
        side_effect=RuntimeError("boom"),
    )

    response = api_client.put(SETTINGS_URL, json={"emails": []})

    assert response.status_code == 500


##############################################################################
# PUT: notify newly added recipients
##############################################################################


def test_put_notifies_only_newly_added_addresses(
    api_client, mocker, existing_emails, mock_added_email
):
    override_jwt(SUPER_ADMIN_CLAIMS)
    existing_emails.side_effect = None
    existing_emails.return_value = "ops@example.com"
    mocker.patch("documentai_api.routers.admin_settings.ssm_service.put_parameter")

    response = api_client.put(SETTINGS_URL, json={"emails": ["ops@example.com", "new@example.com"]})

    assert response.status_code == 200
    mock_added_email.assert_called_once_with("new@example.com")


def test_put_notifies_every_address_when_list_was_empty(api_client, mocker, mock_added_email):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch("documentai_api.routers.admin_settings.ssm_service.put_parameter")

    api_client.put(SETTINGS_URL, json={"emails": ["a@example.com", "b@example.com"]})

    assert [c.args[0] for c in mock_added_email.call_args_list] == [
        "a@example.com",
        "b@example.com",
    ]


def test_put_does_not_notify_when_address_only_differs_by_case(
    api_client, mocker, existing_emails, mock_added_email
):
    override_jwt(SUPER_ADMIN_CLAIMS)
    existing_emails.side_effect = None
    existing_emails.return_value = "Ops@Example.com"
    mocker.patch("documentai_api.routers.admin_settings.ssm_service.put_parameter")

    api_client.put(SETTINGS_URL, json={"emails": ["ops@example.com"]})

    mock_added_email.assert_not_called()


def test_put_notifies_removed_addresses_and_not_the_kept_ones(
    api_client, mocker, existing_emails, mock_added_email, mock_removed_email
):
    override_jwt(SUPER_ADMIN_CLAIMS)
    existing_emails.side_effect = None
    existing_emails.return_value = "a@example.com,b@example.com"
    mocker.patch("documentai_api.routers.admin_settings.ssm_service.put_parameter")

    api_client.put(SETTINGS_URL, json={"emails": ["a@example.com"]})

    mock_removed_email.assert_called_once_with("b@example.com")
    mock_added_email.assert_not_called()


def test_put_notifies_all_removed_when_list_is_cleared(
    api_client, mocker, existing_emails, mock_removed_email
):
    override_jwt(SUPER_ADMIN_CLAIMS)
    existing_emails.side_effect = None
    existing_emails.return_value = "a@example.com,b@example.com"
    mocker.patch("documentai_api.routers.admin_settings.ssm_service.delete_parameter")

    api_client.put(SETTINGS_URL, json={"emails": []})

    assert [c.args[0] for c in mock_removed_email.call_args_list] == [
        "a@example.com",
        "b@example.com",
    ]


def test_put_notifies_both_added_and_removed_in_one_save(
    api_client, mocker, existing_emails, mock_added_email, mock_removed_email
):
    override_jwt(SUPER_ADMIN_CLAIMS)
    existing_emails.side_effect = None
    existing_emails.return_value = "old@example.com,keep@example.com"
    mocker.patch("documentai_api.routers.admin_settings.ssm_service.put_parameter")

    api_client.put(SETTINGS_URL, json={"emails": ["keep@example.com", "new@example.com"]})

    mock_added_email.assert_called_once_with("new@example.com")
    mock_removed_email.assert_called_once_with("old@example.com")


def test_put_does_not_send_removed_when_only_case_differs(
    api_client, mocker, existing_emails, mock_removed_email
):
    override_jwt(SUPER_ADMIN_CLAIMS)
    existing_emails.side_effect = None
    existing_emails.return_value = "Ops@Example.com"
    mocker.patch("documentai_api.routers.admin_settings.ssm_service.put_parameter")

    api_client.put(SETTINGS_URL, json={"emails": ["ops@example.com"]})

    mock_removed_email.assert_not_called()


def test_put_skips_notifications_when_prior_list_unreadable(
    api_client, mocker, existing_emails, mock_added_email, mock_removed_email
):
    override_jwt(SUPER_ADMIN_CLAIMS)
    existing_emails.side_effect = RuntimeError("ssm down")
    mock_put = mocker.patch("documentai_api.routers.admin_settings.ssm_service.put_parameter")

    response = api_client.put(SETTINGS_URL, json={"emails": ["a@example.com"]})

    assert response.status_code == 200
    mock_put.assert_called_once()
    mock_added_email.assert_not_called()
    mock_removed_email.assert_not_called()


def test_put_does_not_notify_when_save_fails(
    api_client, mocker, existing_emails, mock_added_email, mock_removed_email
):
    override_jwt(SUPER_ADMIN_CLAIMS)
    existing_emails.side_effect = None
    existing_emails.return_value = "old@example.com"
    mocker.patch(
        "documentai_api.routers.admin_settings.ssm_service.put_parameter",
        side_effect=RuntimeError("boom"),
    )

    response = api_client.put(SETTINGS_URL, json={"emails": ["a@example.com"]})

    assert response.status_code == 500
    mock_added_email.assert_not_called()
    mock_removed_email.assert_not_called()


##############################################################################
# Slack config
##############################################################################

SLACK_URL = "/v1/admin/settings/slack-config"
WEBHOOK = "https://hooks.slack.com/services/T0123ABCD/B0456EFGH/supersecretvalue"


@pytest.fixture
def slack_param(monkeypatch):
    monkeypatch.setenv("SLACK_CONFIG_PARAM", "/docai/dev/slack-config")


def test_slack_tenant_admin_cannot_access(api_client, slack_param):
    override_jwt(TENANT_ADMIN_CLAIMS)
    assert api_client.get(SLACK_URL).status_code == 403


def test_slack_get_not_configured_when_param_missing(api_client, mocker, slack_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    error = ClientError({"Error": {"Code": "ParameterNotFound", "Message": ""}}, "GetParameter")
    mocker.patch(
        "documentai_api.routers.admin_settings.ssm_service.get_parameter", side_effect=error
    )

    response = api_client.get(SLACK_URL)

    assert response.status_code == 200
    assert response.json() == {"configured": False, "webhook_hint": None}


def test_slack_get_masks_webhook_secret(api_client, mocker, slack_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings.ssm_service.get_parameter", return_value=WEBHOOK
    )

    response = api_client.get(SLACK_URL)

    assert response.status_code == 200
    body = response.json()
    assert body["configured"] is True
    assert "supersecretvalue" not in response.text
    assert body["webhook_hint"].startswith("https://hooks.slack.com/services/T0123ABCD/B0456EFGH/")


def test_slack_get_treats_legacy_non_url_value_as_not_configured(api_client, mocker, slack_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    legacy = '{"slack": {"team_id": "T1", "channels": {"alerts": "C1"}}}'
    mocker.patch(
        "documentai_api.routers.admin_settings.ssm_service.get_parameter", return_value=legacy
    )

    response = api_client.get(SLACK_URL)

    assert response.status_code == 200
    assert response.json() == {"configured": False, "webhook_hint": None}


def test_slack_get_returns_501_when_param_not_configured(api_client, monkeypatch):
    monkeypatch.delenv("SLACK_CONFIG_PARAM", raising=False)
    override_jwt(SUPER_ADMIN_CLAIMS)
    assert api_client.get(SLACK_URL).status_code == 501


def test_slack_put_saves_secure_string_and_masks_response(api_client, mocker, slack_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mock_put = mocker.patch("documentai_api.routers.admin_settings.ssm_service.put_parameter")

    response = api_client.put(SLACK_URL, json={"webhook_url": WEBHOOK})

    assert response.status_code == 200
    assert "supersecretvalue" not in response.text
    mock_put.assert_called_once_with("/docai/dev/slack-config", WEBHOOK, secure=True)


@pytest.mark.parametrize("bad", ["", "not a url", "https://example.com/services/T/B/x"])
def test_slack_put_rejects_non_slack_urls(api_client, mocker, slack_param, bad):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mock_put = mocker.patch("documentai_api.routers.admin_settings.ssm_service.put_parameter")

    response = api_client.put(SLACK_URL, json={"webhook_url": bad})

    assert response.status_code == 422
    mock_put.assert_not_called()


def test_slack_test_returns_sent(api_client, mocker, slack_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch("documentai_api.routers.admin_settings.send_slack_message", return_value="sent")

    response = api_client.post(f"{SLACK_URL}/test")

    assert response.status_code == 200
    assert response.json() == {"status": "sent"}


def test_slack_test_returns_400_when_not_configured(api_client, mocker, slack_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch("documentai_api.routers.admin_settings.send_slack_message", return_value="skipped")

    assert api_client.post(f"{SLACK_URL}/test").status_code == 400


def test_slack_test_returns_502_when_post_fails(api_client, mocker, slack_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch("documentai_api.routers.admin_settings.send_slack_message", return_value="failed")

    assert api_client.post(f"{SLACK_URL}/test").status_code == 502


def test_slack_delete_removes_parameter(api_client, mocker, slack_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mock_delete = mocker.patch("documentai_api.routers.admin_settings.ssm_service.delete_parameter")

    response = api_client.delete(SLACK_URL)

    assert response.status_code == 200
    assert response.json() == {"configured": False, "webhook_hint": None}
    mock_delete.assert_called_once_with("/docai/dev/slack-config")


def test_slack_delete_returns_500_on_failure(api_client, mocker, slack_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings.ssm_service.delete_parameter",
        side_effect=RuntimeError("boom"),
    )

    assert api_client.delete(SLACK_URL).status_code == 500


def test_slack_delete_requires_super_admin(api_client, slack_param):
    override_jwt(TENANT_ADMIN_CLAIMS)
    assert api_client.delete(SLACK_URL).status_code == 403


##############################################################################
# Usage report emails
##############################################################################

DIGEST_URL = "/v1/admin/settings/usage-report-emails"


@pytest.fixture
def digest_param(monkeypatch):
    monkeypatch.setenv("USAGE_REPORT_EMAILS_PARAM", "/docai/dev/usage-report-emails")


def test_digest_emails_tenant_admin_cannot_access(api_client, digest_param):
    override_jwt(TENANT_ADMIN_CLAIMS)
    assert api_client.get(DIGEST_URL).status_code == 403


def test_digest_emails_get_returns_empty_when_param_not_found(api_client, mocker, digest_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    error = ClientError({"Error": {"Code": "ParameterNotFound", "Message": ""}}, "GetParameter")
    mocker.patch(
        "documentai_api.routers.admin_settings.ssm_service.get_parameter", side_effect=error
    )

    response = api_client.get(DIGEST_URL)

    assert response.status_code == 200
    assert response.json()["emails"] == []


def test_digest_emails_get_returns_parsed_list(api_client, mocker, digest_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings.ssm_service.get_parameter",
        return_value="ops@example.com, digest@example.com",
    )

    response = api_client.get(DIGEST_URL)

    assert response.status_code == 200
    assert response.json()["emails"] == ["ops@example.com", "digest@example.com"]


def test_digest_emails_get_returns_501_when_param_not_configured(api_client, monkeypatch):
    monkeypatch.delenv("USAGE_REPORT_EMAILS_PARAM", raising=False)
    override_jwt(SUPER_ADMIN_CLAIMS)
    assert api_client.get(DIGEST_URL).status_code == 501


def test_digest_emails_put_saves_and_returns_emails(api_client, mocker, digest_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mock_put = mocker.patch("documentai_api.routers.admin_settings.ssm_service.put_parameter")

    response = api_client.put(DIGEST_URL, json={"emails": ["ops@example.com"]})

    assert response.status_code == 200
    assert response.json()["emails"] == ["ops@example.com"]
    mock_put.assert_called_once_with("/docai/dev/usage-report-emails", "ops@example.com")


def test_digest_emails_put_rejects_invalid_email(api_client, digest_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    assert api_client.put(DIGEST_URL, json={"emails": ["not-an-email"]}).status_code == 422


def test_digest_emails_put_empty_list_deletes_parameter(api_client, mocker, digest_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch("documentai_api.routers.admin_settings.ssm_service.put_parameter")
    mock_delete = mocker.patch("documentai_api.routers.admin_settings.ssm_service.delete_parameter")

    response = api_client.put(DIGEST_URL, json={"emails": []})

    assert response.status_code == 200
    assert response.json()["emails"] == []
    mock_delete.assert_called_once_with("/docai/dev/usage-report-emails")


def test_digest_emails_test_sends_to_all_recipients(api_client, mocker, digest_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings.ssm_service.get_parameter",
        return_value="a@example.com,b@example.com",
    )
    mock_test = mocker.patch(
        "documentai_api.routers.admin_settings.send_test_notification", return_value="sent"
    )

    response = api_client.post(f"{DIGEST_URL}/test")

    assert response.status_code == 200
    assert response.json()["status"] == "sent"
    assert set(response.json()["recipients"]) == {"a@example.com", "b@example.com"}
    assert mock_test.call_count == 2


def test_digest_emails_test_returns_400_when_no_recipients(api_client, mocker, digest_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    error = ClientError({"Error": {"Code": "ParameterNotFound", "Message": ""}}, "GetParameter")
    mocker.patch(
        "documentai_api.routers.admin_settings.ssm_service.get_parameter", side_effect=error
    )

    assert api_client.post(f"{DIGEST_URL}/test").status_code == 400
