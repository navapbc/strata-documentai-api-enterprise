"""Tests for email utility."""

import pytest

from documentai_api.utils.email import (
    send_access_request_admin_notification,
    send_access_request_confirmation,
    send_approval_email,
    send_recipient_added_email,
    send_recipient_removed_email,
)


@pytest.fixture(autouse=True)
def ses_env(monkeypatch):
    monkeypatch.setenv("SES_ENABLED", "true")
    monkeypatch.setenv("SES_SENDER", "noreply@example.com")


def test_send_approval_email_skips_when_ses_disabled(monkeypatch, mocker):
    monkeypatch.setenv("SES_ENABLED", "false")  # override fixture default
    mock_send = mocker.patch("documentai_api.utils.email.ses_service.send_email")

    result = send_approval_email("test-username")

    assert result == "skipped"
    mock_send.assert_not_called()


def test_send_approval_email_skips_when_no_sender(monkeypatch, mocker):
    monkeypatch.delenv("SES_SENDER")  # override fixture default
    mocker.patch("documentai_api.utils.email.ses_service.send_email")
    mock_cognito = mocker.patch("documentai_api.services.cognito.get_user_email")

    result = send_approval_email("test-username")

    assert result == "skipped"
    mock_cognito.assert_not_called()


def test_send_approval_email_sends_when_configured(monkeypatch, mocker):
    monkeypatch.setenv("APP_BASE_URL", "https://app.example.com")
    mocker.patch(
        "documentai_api.utils.email.cognito_service.get_user_email",
        return_value="user@example.com",
    )
    mock_send = mocker.patch("documentai_api.utils.email.ses_service.send_email")

    result = send_approval_email("test-username")

    assert result == "sent"
    mock_send.assert_called_once()
    kwargs = mock_send.call_args.kwargs
    assert kwargs["sender"] == "DocumentAI <noreply@example.com>"
    assert kwargs["recipient"] == "user@example.com"
    assert "https://app.example.com" in kwargs["html_body"]


def test_send_approval_email_skips_when_no_email_found(mocker):
    mocker.patch("documentai_api.utils.email.cognito_service.get_user_email", return_value=None)
    mock_send = mocker.patch("documentai_api.utils.email.ses_service.send_email")

    result = send_approval_email("test-username")

    assert result == "skipped"
    mock_send.assert_not_called()


def test_send_approval_email_returns_failed_on_cognito_error(mocker):
    mocker.patch(
        "documentai_api.utils.email.cognito_service.get_user_email",
        side_effect=Exception("Cognito error"),
    )

    assert send_approval_email("test-username") == "failed"


def test_send_approval_email_returns_failed_on_ses_error(mocker):
    mocker.patch(
        "documentai_api.utils.email.cognito_service.get_user_email",
        return_value="user@example.com",
    )
    mocker.patch(
        "documentai_api.utils.email.ses_service.send_email", side_effect=Exception("SES error")
    )

    assert send_approval_email("test-username") == "failed"


##############################################################################
# send_access_request_confirmation
##############################################################################


def test_send_access_request_confirmation_skips_when_ses_disabled(monkeypatch, mocker):
    monkeypatch.setenv("SES_ENABLED", "false")
    mock_send = mocker.patch("documentai_api.utils.email.ses_service.send_email")

    result = send_access_request_confirmation("user@example.com")

    assert result == "skipped"
    mock_send.assert_not_called()


def test_send_access_request_confirmation_skips_when_no_sender(monkeypatch, mocker):
    monkeypatch.delenv("SES_SENDER")
    mock_send = mocker.patch("documentai_api.utils.email.ses_service.send_email")

    result = send_access_request_confirmation("user@example.com")

    assert result == "skipped"
    mock_send.assert_not_called()


def test_send_access_request_confirmation_sends_when_configured(monkeypatch, mocker):
    monkeypatch.setenv("APP_BASE_URL", "https://app.example.com")
    mock_send = mocker.patch("documentai_api.utils.email.ses_service.send_email")

    result = send_access_request_confirmation("user@example.com")

    assert result == "sent"
    mock_send.assert_called_once()
    assert mock_send.call_args.kwargs["recipient"] == "user@example.com"


def test_send_access_request_confirmation_returns_failed_on_ses_error(mocker):
    mocker.patch("documentai_api.utils.email.ses_service.send_email", side_effect=Exception("SES"))

    assert send_access_request_confirmation("user@example.com") == "failed"


##############################################################################
# send_access_request_admin_notification
##############################################################################


def test_send_access_request_admin_notification_skips_when_ses_disabled(monkeypatch, mocker):
    monkeypatch.setenv("SES_ENABLED", "false")
    mock_send = mocker.patch("documentai_api.utils.email.ses_service.send_email")

    result = send_access_request_admin_notification("user@example.com", "admin@example.com")

    assert result == "skipped"
    mock_send.assert_not_called()


def test_send_access_request_admin_notification_sends_when_configured(monkeypatch, mocker):
    monkeypatch.setenv("APP_BASE_URL", "https://app.example.com")
    mock_send = mocker.patch("documentai_api.utils.email.ses_service.send_email")

    result = send_access_request_admin_notification("user@example.com", "admin@example.com")

    assert result == "sent"
    mock_send.assert_called_once()
    assert mock_send.call_args.kwargs["recipient"] == "admin@example.com"
    assert "user@example.com" in mock_send.call_args.kwargs["subject"]


def test_send_access_request_admin_notification_returns_failed_on_ses_error(mocker):
    mocker.patch("documentai_api.utils.email.ses_service.send_email", side_effect=Exception("SES"))

    assert (
        send_access_request_admin_notification("user@example.com", "admin@example.com") == "failed"
    )


def test_send_recipient_added_email_skips_when_ses_disabled(monkeypatch, mocker):
    monkeypatch.setenv("SES_ENABLED", "false")
    mock_send = mocker.patch("documentai_api.utils.email.ses_service.send_email")

    assert send_recipient_added_email("new@example.com") == "skipped"
    mock_send.assert_not_called()


def test_send_recipient_added_email_skips_when_no_sender(monkeypatch, mocker):
    monkeypatch.delenv("SES_SENDER")
    mock_send = mocker.patch("documentai_api.utils.email.ses_service.send_email")

    assert send_recipient_added_email("new@example.com") == "skipped"
    mock_send.assert_not_called()


def test_send_recipient_added_email_sends_when_configured(monkeypatch, mocker):
    monkeypatch.setenv("APP_BASE_URL", "https://app.example.com")
    mock_send = mocker.patch("documentai_api.utils.email.ses_service.send_email")

    result = send_recipient_added_email("new@example.com")

    assert result == "sent"
    kwargs = mock_send.call_args.kwargs
    assert kwargs["recipient"] == "new@example.com"
    assert "Added" in kwargs["subject"]
    assert "daily summary" in kwargs["html_body"]
    assert "daily summary" in kwargs["text_body"]


def test_send_recipient_added_email_returns_failed_on_ses_error(mocker):
    mocker.patch(
        "documentai_api.utils.email.ses_service.send_email", side_effect=RuntimeError("boom")
    )

    assert send_recipient_added_email("new@example.com") == "failed"


def test_send_recipient_removed_email_skips_when_ses_disabled(monkeypatch, mocker):
    monkeypatch.setenv("SES_ENABLED", "false")
    mock_send = mocker.patch("documentai_api.utils.email.ses_service.send_email")

    assert send_recipient_removed_email("old@example.com") == "skipped"
    mock_send.assert_not_called()


def test_send_recipient_removed_email_skips_when_no_sender(monkeypatch, mocker):
    monkeypatch.delenv("SES_SENDER")
    mock_send = mocker.patch("documentai_api.utils.email.ses_service.send_email")

    assert send_recipient_removed_email("old@example.com") == "skipped"
    mock_send.assert_not_called()


def test_send_recipient_removed_email_sends_when_configured(mocker):
    mock_send = mocker.patch("documentai_api.utils.email.ses_service.send_email")

    result = send_recipient_removed_email("old@example.com")

    assert result == "sent"
    kwargs = mock_send.call_args.kwargs
    assert kwargs["recipient"] == "old@example.com"
    assert "Removed" in kwargs["subject"]
    assert "No further access request notifications" in kwargs["html_body"]
    assert "No further access request notifications" in kwargs["text_body"]


def test_send_recipient_removed_email_returns_failed_on_ses_error(mocker):
    mocker.patch(
        "documentai_api.utils.email.ses_service.send_email", side_effect=RuntimeError("boom")
    )

    assert send_recipient_removed_email("old@example.com") == "failed"


@pytest.mark.parametrize(
    "template",
    [
        "access_request.html",
        "access_request_admin.html",
        "approval.html",
        "notification_recipient_added.html",
        "notification_recipient_removed.html",
        "test_notification.html",
    ],
)
def test_templates_share_base_layout(template):
    from documentai_api.utils.email import _render

    html = _render(
        template,
        app_base_url="https://app.example.com/",
        user_email="new@example.com",
        admin_users_url="https://app.example.com/#users",
    )
    assert html.startswith("<!DOCTYPE html>")
    assert '<img src="https://app.example.com/email-logo.png"' in html
    assert "<title></title>" not in html
    assert "You are receiving this because" in html
    # The old blue banner header is gone
    assert "#eff6ff" not in html


def test_send_test_notification_uses_template(mocker, monkeypatch):
    monkeypatch.setenv("SES_ENABLED", "true")
    monkeypatch.setenv("SES_SENDER", "noreply@example.com")
    monkeypatch.setenv("APP_BASE_URL", "https://app.example.com")
    mock_send = mocker.patch("documentai_api.utils.email.ses_service.send_email")
    from documentai_api.utils.email import send_test_notification

    assert send_test_notification("ops@example.com") == "sent"
    kwargs = mock_send.call_args.kwargs
    assert "email-logo.png" in kwargs["html_body"]
    assert "email delivery to this address is working" in kwargs["text_body"]
