"""Tests for /v1/admin/settings/notification-recipients and /slack-config."""

import pytest

from tests.helpers.fixtures.claims import SUPER_ADMIN_CLAIMS, TENANT_ADMIN_CLAIMS, override_jwt

RECIPIENTS_URL = "/v1/admin/settings/notification-recipients"
RECIPIENT_ID = "11111111-1111-1111-1111-111111111111"
RECIPIENT_URL = f"{RECIPIENTS_URL}/{RECIPIENT_ID}"

_STORED_RECIPIENT = {
    "id": RECIPIENT_ID,
    "email": "ops@example.com",
    "sendAccessRequestNotifications": True,
    "sendUsageReportNotifications": False,
    "createdAt": "2026-01-01T00:00:00+00:00",
    "updatedAt": "2026-01-01T00:00:00+00:00",
}


@pytest.fixture(autouse=True)
def mock_added_email(mocker):
    return mocker.patch(
        "documentai_api.routers.admin_settings.send_recipient_added_email", return_value="sent"
    )


@pytest.fixture(autouse=True)
def mock_removed_email(mocker):
    return mocker.patch(
        "documentai_api.routers.admin_settings.send_recipient_removed_email", return_value="sent"
    )


@pytest.fixture(autouse=True)
def mock_test_notification(mocker):
    return mocker.patch(
        "documentai_api.routers.admin_settings.send_test_notification", return_value="sent"
    )


##############################################################################
# Authorization
##############################################################################


def test_unauthenticated_returns_401(api_client):
    assert api_client.get(RECIPIENTS_URL).status_code == 401


def test_tenant_admin_cannot_list(api_client):
    override_jwt(TENANT_ADMIN_CLAIMS)
    assert api_client.get(RECIPIENTS_URL).status_code == 403


def test_tenant_admin_cannot_create(api_client):
    override_jwt(TENANT_ADMIN_CLAIMS)
    assert (
        api_client.post(
            RECIPIENTS_URL,
            json={"email": "ops@example.com", "sendAccessRequestNotifications": True},
        ).status_code
        == 403
    )


##############################################################################
# GET /notification-recipients
##############################################################################


def test_list_returns_empty_when_no_recipients(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.list_all", return_value=[]
    )

    response = api_client.get(RECIPIENTS_URL)

    assert response.status_code == 200
    assert response.json() == []


def test_list_returns_all_recipients(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.list_all",
        return_value=[_STORED_RECIPIENT],
    )

    response = api_client.get(RECIPIENTS_URL)

    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]["id"] == RECIPIENT_ID
    assert data[0]["email"] == "ops@example.com"
    assert data[0]["sendAccessRequestNotifications"] is True
    assert data[0]["sendUsageReportNotifications"] is False


def test_list_returns_recipients_sorted_by_email(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.list_all",
        return_value=[
            {**_STORED_RECIPIENT, "id": "3", "email": "zed@example.com"},
            {**_STORED_RECIPIENT, "id": "1", "email": "amy@example.com"},
            {**_STORED_RECIPIENT, "id": "2", "email": "mike@example.com"},
        ],
    )

    response = api_client.get(RECIPIENTS_URL)

    assert [r["email"] for r in response.json()] == [
        "amy@example.com",
        "mike@example.com",
        "zed@example.com",
    ]


##############################################################################
# POST /notification-recipients
##############################################################################


def test_create_returns_201_with_recipient(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.create_recipient",
        return_value=_STORED_RECIPIENT,
    )

    response = api_client.post(
        RECIPIENTS_URL,
        json={"email": "ops@example.com", "sendAccessRequestNotifications": True},
    )

    assert response.status_code == 201
    data = response.json()
    assert data["id"] == RECIPIENT_ID
    assert data["email"] == "ops@example.com"


def test_create_passes_digest_frequency_and_day(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    create = mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.create_recipient",
        return_value=_STORED_RECIPIENT,
    )

    api_client.post(
        RECIPIENTS_URL,
        json={"email": "ops@example.com", "digestFrequency": "weekly", "digestDay": 4},
    )

    assert create.call_args.kwargs["digest_frequency"] == "weekly"
    assert create.call_args.kwargs["digest_day"] == 4


def test_create_weekly_without_day_defaults_to_monday(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    create = mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.create_recipient",
        return_value=_STORED_RECIPIENT,
    )

    api_client.post(RECIPIENTS_URL, json={"email": "ops@example.com", "digestFrequency": "weekly"})

    assert create.call_args.kwargs["digest_day"] == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"digestFrequency": "weekly", "digestDay": 7},
        {"digestFrequency": "daily", "digestDay": 1},
        {"digestFrequency": "monthly", "digestDay": 1},
        {"digestFrequency": "yearly"},
    ],
)
def test_create_rejects_invalid_digest_settings(api_client, payload):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.post(RECIPIENTS_URL, json={"email": "ops@example.com", **payload})
    assert response.status_code == 422


def test_create_sends_added_email(api_client, mocker, mock_added_email):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.create_recipient",
        return_value=_STORED_RECIPIENT,
    )

    api_client.post(
        RECIPIENTS_URL,
        json={"email": "ops@example.com", "sendAccessRequestNotifications": True},
    )

    mock_added_email.assert_called_once_with("ops@example.com")


def test_create_defaults_both_notifications_on(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mock_create = mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.create_recipient",
        return_value=_STORED_RECIPIENT,
    )

    api_client.post(RECIPIENTS_URL, json={"email": "ops@example.com"})

    kwargs = mock_create.call_args.kwargs
    assert kwargs["send_access_request_notifications"] is True
    assert kwargs["send_usage_report_notifications"] is True


def test_create_respects_explicit_opt_out(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mock_create = mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.create_recipient",
        return_value=_STORED_RECIPIENT,
    )

    api_client.post(
        RECIPIENTS_URL,
        json={"email": "ops@example.com", "sendUsageReportNotifications": False},
    )

    kwargs = mock_create.call_args.kwargs
    assert kwargs["send_access_request_notifications"] is True
    assert kwargs["send_usage_report_notifications"] is False


def test_create_normalizes_email_to_lowercase(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mock_create = mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.create_recipient",
        return_value=_STORED_RECIPIENT,
    )

    api_client.post(RECIPIENTS_URL, json={"email": "OPS@EXAMPLE.COM"})

    mock_create.assert_called_once()
    assert mock_create.call_args.kwargs["email"] == "ops@example.com"


def test_create_returns_409_when_email_already_exists(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.create_recipient",
        side_effect=ValueError("already exists"),
    )

    response = api_client.post(RECIPIENTS_URL, json={"email": "ops@example.com"})

    assert response.status_code == 409


def test_create_rejects_invalid_email(api_client):
    override_jwt(SUPER_ADMIN_CLAIMS)
    assert api_client.post(RECIPIENTS_URL, json={"email": "not-an-email"}).status_code == 422


##############################################################################
# PUT /notification-recipients/{id}
##############################################################################


def test_update_returns_updated_recipient(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.get",
        return_value=_STORED_RECIPIENT,
    )
    updated = {**_STORED_RECIPIENT, "sendUsageReportNotifications": True}
    mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.update", return_value=updated
    )

    response = api_client.put(
        RECIPIENT_URL,
        json={"email": "ops@example.com", "sendUsageReportNotifications": True},
    )

    assert response.status_code == 200
    assert response.json()["sendUsageReportNotifications"] is True


def test_update_returns_404_when_not_found(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch("documentai_api.routers.admin_settings._recipients_table.get", return_value=None)

    assert api_client.put(RECIPIENT_URL, json={"email": "ops@example.com"}).status_code == 404


##############################################################################
# DELETE /notification-recipients/{id}
##############################################################################


def test_delete_returns_204(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.get",
        return_value=_STORED_RECIPIENT,
    )
    mocker.patch("documentai_api.routers.admin_settings._recipients_table.delete")

    assert api_client.delete(RECIPIENT_URL).status_code == 204


def test_delete_sends_removed_email(api_client, mocker, mock_removed_email):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.get",
        return_value=_STORED_RECIPIENT,
    )
    mocker.patch("documentai_api.routers.admin_settings._recipients_table.delete")

    api_client.delete(RECIPIENT_URL)

    mock_removed_email.assert_called_once_with("ops@example.com")


def test_delete_returns_404_when_not_found(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch("documentai_api.routers.admin_settings._recipients_table.get", return_value=None)

    assert api_client.delete(RECIPIENT_URL).status_code == 404


##############################################################################
# POST /notification-recipients/{id}/test
##############################################################################


def test_test_sends_email_to_recipient(api_client, mocker, mock_test_notification):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.get",
        return_value=_STORED_RECIPIENT,
    )

    response = api_client.post(f"{RECIPIENT_URL}/test")

    assert response.status_code == 200
    assert response.json() == {"status": "sent", "recipient": "ops@example.com"}
    mock_test_notification.assert_called_once_with("ops@example.com")


def test_test_returns_404_when_not_found(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch("documentai_api.routers.admin_settings._recipients_table.get", return_value=None)

    assert api_client.post(f"{RECIPIENT_URL}/test").status_code == 404


##############################################################################
# Hide sensitive data
##############################################################################

HIDE_HEADERS = {"X-Hide-Sensitive-Data": "true"}


def test_list_masks_email_when_hide_sensitive_data(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.list_all",
        return_value=[_STORED_RECIPIENT],
    )

    masked = api_client.get(RECIPIENTS_URL, headers=HIDE_HEADERS).json()[0]
    unmasked = api_client.get(RECIPIENTS_URL).json()[0]

    assert masked["email"] != "ops@example.com"
    assert (
        masked["email"] == api_client.get(RECIPIENTS_URL, headers=HIDE_HEADERS).json()[0]["email"]
    )
    assert masked["id"] == RECIPIENT_ID
    assert unmasked["email"] == "ops@example.com"


def test_update_masks_email_and_keeps_stored_address(api_client, mocker):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.get",
        return_value=_STORED_RECIPIENT,
    )
    update = mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.update",
        return_value=_STORED_RECIPIENT,
    )

    response = api_client.put(
        RECIPIENT_URL,
        json={"email": "fake@demo.gov", "sendUsageReportNotifications": True},
        headers=HIDE_HEADERS,
    )

    assert response.status_code == 200
    assert response.json()["email"] != "ops@example.com"
    assert "email" not in update.call_args.kwargs


def test_test_masks_recipient_when_hide_sensitive_data(api_client, mocker, mock_test_notification):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.routers.admin_settings._recipients_table.get",
        return_value=_STORED_RECIPIENT,
    )

    response = api_client.post(f"{RECIPIENT_URL}/test", headers=HIDE_HEADERS)

    assert response.json()["recipient"] != "ops@example.com"
    mock_test_notification.assert_called_once_with("ops@example.com")


##############################################################################
# Slack config
##############################################################################

from botocore.exceptions import ClientError  # noqa: E402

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
    mocker.patch(
        "documentai_api.routers.admin_settings.ssm_service.get_parameter",
        return_value='{"slack": {"team_id": "T1"}}',
    )

    assert api_client.get(SLACK_URL).json() == {"configured": False, "webhook_hint": None}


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

    assert api_client.put(SLACK_URL, json={"webhook_url": bad}).status_code == 422
    mock_put.assert_not_called()


def test_slack_test_returns_sent(api_client, mocker, slack_param):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch("documentai_api.routers.admin_settings.send_slack_message", return_value="sent")

    assert api_client.post(f"{SLACK_URL}/test").json() == {"status": "sent"}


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
# Usage digest schedule
##############################################################################

SCHEDULE_URL = "/v1/admin/settings/usage-digest-schedule"
SCHEDULE_PARAM = "/docai/dev/usage-digest/schedule"


@pytest.fixture
def ssm_prefix(monkeypatch):
    monkeypatch.setenv("SSM_PREFIX", "/docai/dev")


def _param_not_found() -> ClientError:
    return ClientError({"Error": {"Code": "ParameterNotFound", "Message": ""}}, "GetParameter")


def test_schedule_tenant_admin_cannot_access(api_client, ssm_prefix):
    override_jwt(TENANT_ADMIN_CLAIMS)
    assert api_client.get(SCHEDULE_URL).status_code == 403


def test_schedule_get_returns_default_when_not_saved(api_client, mocker, ssm_prefix):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mock_get = mocker.patch(
        "documentai_api.utils.digest_schedule.ssm_service.get_parameter",
        side_effect=_param_not_found(),
    )

    response = api_client.get(SCHEDULE_URL)

    assert response.status_code == 200
    assert response.json() == {"hour": 8, "timezone": "America/New_York"}
    mock_get.assert_called_once_with(SCHEDULE_PARAM)


def test_schedule_get_returns_saved_value(api_client, mocker, ssm_prefix):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.utils.digest_schedule.ssm_service.get_parameter",
        return_value='{"hour": 9, "timezone": "America/Chicago"}',
    )

    assert api_client.get(SCHEDULE_URL).json() == {"hour": 9, "timezone": "America/Chicago"}


def test_schedule_get_returns_500_on_ssm_error(api_client, mocker, ssm_prefix):
    override_jwt(SUPER_ADMIN_CLAIMS)
    error = ClientError({"Error": {"Code": "AccessDenied", "Message": ""}}, "GetParameter")
    mocker.patch(
        "documentai_api.utils.digest_schedule.ssm_service.get_parameter", side_effect=error
    )

    assert api_client.get(SCHEDULE_URL).status_code == 500


def test_schedule_put_saves_json(api_client, mocker, ssm_prefix):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mock_put = mocker.patch("documentai_api.utils.digest_schedule.ssm_service.put_parameter")

    response = api_client.put(SCHEDULE_URL, json={"hour": 9, "timezone": "America/Los_Angeles"})

    assert response.status_code == 200
    assert response.json() == {"hour": 9, "timezone": "America/Los_Angeles"}
    mock_put.assert_called_once_with(SCHEDULE_PARAM, '{"hour":9,"timezone":"America/Los_Angeles"}')


@pytest.mark.parametrize(
    "body",
    [
        {"hour": 24, "timezone": "America/New_York"},
        {"hour": -1, "timezone": "America/New_York"},
        {"hour": 8, "timezone": "Mars/Olympus"},
        {"hour": 8, "timezone": "../etc/passwd"},
        {"hour": 8},
    ],
)
def test_schedule_put_rejects_invalid(api_client, mocker, ssm_prefix, body):
    override_jwt(SUPER_ADMIN_CLAIMS)
    mock_put = mocker.patch("documentai_api.utils.digest_schedule.ssm_service.put_parameter")

    assert api_client.put(SCHEDULE_URL, json=body).status_code == 422
    mock_put.assert_not_called()


def test_schedule_put_returns_501_without_ssm_prefix(api_client, monkeypatch):
    monkeypatch.delenv("SSM_PREFIX", raising=False)
    override_jwt(SUPER_ADMIN_CLAIMS)

    response = api_client.put(SCHEDULE_URL, json={"hour": 9, "timezone": "UTC"})

    assert response.status_code == 501
