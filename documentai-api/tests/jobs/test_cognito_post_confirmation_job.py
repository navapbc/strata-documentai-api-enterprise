"""Tests for jobs/cognito_post_confirmation."""

import pytest

from documentai_api.jobs.cognito_post_confirmation.handler import handler
from documentai_api.jobs.cognito_post_confirmation.main import main
from documentai_api.schemas.notification_recipients import NotificationRecipientRecord


def _event(
    trigger_source: str = "PostConfirmation_ConfirmSignUp", email: str = "user@example.com"
) -> dict[str, object]:
    return {
        "triggerSource": trigger_source,
        "request": {"userAttributes": {"email": email}},
    }


def _recipient(email: str) -> dict[str, object]:
    return {
        NotificationRecipientRecord.ID: "aaaa-1111",
        NotificationRecipientRecord.EMAIL: email,
        NotificationRecipientRecord.SEND_ACCESS_REQUEST_NOTIFICATIONS: True,
        NotificationRecipientRecord.SEND_USAGE_REPORT_NOTIFICATIONS: False,
    }


@pytest.fixture(autouse=True)
def ses_env(monkeypatch):
    monkeypatch.setenv("SES_ENABLED", "true")
    monkeypatch.setenv("SES_SENDER", "noreply@example.com")
    monkeypatch.setenv("APP_BASE_URL", "https://app.example.com")


# ---------------------------------------------------------------------------
# handler
# ---------------------------------------------------------------------------


def test_handler_returns_event_unchanged_for_wrong_trigger_source(mocker):
    mock_main = mocker.patch("documentai_api.jobs.cognito_post_confirmation.handler.main")
    event = _event(trigger_source="PostConfirmation_ConfirmForgotPassword")

    result = handler(event, None)

    assert result is event
    mock_main.assert_not_called()


def test_handler_returns_event_even_on_exception(mocker):
    mocker.patch(
        "documentai_api.jobs.cognito_post_confirmation.handler.main",
        side_effect=Exception("boom"),
    )

    result = handler(_event(), None)

    assert result["triggerSource"] == "PostConfirmation_ConfirmSignUp"


def test_handler_calls_main_for_confirm_signup(mocker):
    mock_main = mocker.patch("documentai_api.jobs.cognito_post_confirmation.handler.main")
    event = _event()

    handler(event, None)

    mock_main.assert_called_once_with(event)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def test_main_sends_confirmation_and_notifies_admins(mocker):
    mocker.patch(
        "documentai_api.jobs.cognito_post_confirmation.main._recipients_table.get_by_notification_type",
        return_value=[_recipient("ops@example.com"), _recipient("admin@example.com")],
    )
    mock_confirmation = mocker.patch(
        "documentai_api.jobs.cognito_post_confirmation.main.send_access_request_confirmation",
        return_value="sent",
    )
    mock_notify = mocker.patch(
        "documentai_api.jobs.cognito_post_confirmation.main.send_access_request_admin_notification",
        return_value="sent",
    )

    main(_event())

    mock_confirmation.assert_called_once_with("user@example.com")
    assert mock_notify.call_count == 2
    notified = {call.args[1] for call in mock_notify.call_args_list}
    assert notified == {"ops@example.com", "admin@example.com"}


def test_main_skips_when_no_email(mocker):
    mock_confirmation = mocker.patch(
        "documentai_api.jobs.cognito_post_confirmation.main.send_access_request_confirmation"
    )

    main(_event(email=""))

    mock_confirmation.assert_not_called()


def test_main_sends_confirmation_with_empty_admin_list(mocker):
    mocker.patch(
        "documentai_api.jobs.cognito_post_confirmation.main._recipients_table.get_by_notification_type",
        return_value=[],
    )
    mock_confirmation = mocker.patch(
        "documentai_api.jobs.cognito_post_confirmation.main.send_access_request_confirmation",
        return_value="sent",
    )
    mock_notify = mocker.patch(
        "documentai_api.jobs.cognito_post_confirmation.main.send_access_request_admin_notification"
    )

    main(_event())

    mock_confirmation.assert_called_once_with("user@example.com")
    mock_notify.assert_not_called()


def test_main_continues_when_ses_fails(mocker):
    mocker.patch(
        "documentai_api.jobs.cognito_post_confirmation.main._recipients_table.get_by_notification_type",
        return_value=[_recipient("ops@example.com")],
    )
    mocker.patch(
        "documentai_api.jobs.cognito_post_confirmation.main.send_access_request_confirmation",
        return_value="failed",
    )
    mock_notify = mocker.patch(
        "documentai_api.jobs.cognito_post_confirmation.main.send_access_request_admin_notification",
        return_value="sent",
    )

    main(_event())

    mock_notify.assert_called_once()
