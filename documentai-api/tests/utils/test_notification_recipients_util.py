"""Tests for utils/notification_recipients.py."""

import pytest

from documentai_api.schemas.notification_recipients import (
    NotificationRecipientRecord,
    NotificationRecipientsTable,
)


@pytest.fixture(autouse=True)
def table_env(monkeypatch):
    monkeypatch.setenv(
        "EMAIL_NOTIFICATION_RECIPIENTS_TABLE_NAME", "test-email-notification-recipients"
    )


@pytest.fixture
def table():
    return NotificationRecipientsTable()


##############################################################################
# create_recipient
##############################################################################


def test_create_recipient_generates_uuid_pk(table, mocker):
    mock_create = mocker.patch.object(table, "create", return_value={"id": "some-uuid"})
    mocker.patch.object(table, "get_by_email", return_value=None)

    table.create_recipient("ops@example.com", True, False)

    item = mock_create.call_args.args[0]
    assert NotificationRecipientRecord.ID in item
    assert len(item[NotificationRecipientRecord.ID]) == 36  # UUID format
    assert item[NotificationRecipientRecord.EMAIL] == "ops@example.com"
    assert item[NotificationRecipientRecord.SEND_ACCESS_REQUEST_NOTIFICATIONS] is True
    assert item[NotificationRecipientRecord.SEND_USAGE_REPORT_NOTIFICATIONS] is False


def test_create_recipient_raises_when_email_already_exists(table, mocker):
    mocker.patch.object(table, "get_by_email", return_value={"id": "existing-id"})

    with pytest.raises(ValueError, match="already exists"):
        table.create_recipient("ops@example.com", True, False)


##############################################################################
# get_by_email
##############################################################################


def test_get_by_email_returns_recipient(table, mocker):
    stored = {"id": "some-uuid", "email": "ops@example.com"}
    mocker.patch.object(table, "query", return_value=([stored], None))

    result = table.get_by_email("ops@example.com")

    assert result == stored


def test_get_by_email_returns_none_when_not_found(table, mocker):
    mocker.patch.object(table, "query", return_value=([], None))

    assert table.get_by_email("missing@example.com") is None


def test_get_by_email_queries_email_index(table, mocker):
    mock_query = mocker.patch.object(table, "query", return_value=([], None))

    table.get_by_email("ops@example.com")

    assert mock_query.call_args.kwargs["index_name"] == "EmailIndex"


##############################################################################
# get_by_notification_type
##############################################################################


def test_get_by_notification_type_returns_matching_recipients(table, mocker):
    recipients = [
        {
            "id": "1",
            "email": "a@example.com",
            NotificationRecipientRecord.SEND_ACCESS_REQUEST_NOTIFICATIONS: True,
        },
        {
            "id": "2",
            "email": "b@example.com",
            NotificationRecipientRecord.SEND_ACCESS_REQUEST_NOTIFICATIONS: False,
        },
        {
            "id": "3",
            "email": "c@example.com",
            NotificationRecipientRecord.SEND_ACCESS_REQUEST_NOTIFICATIONS: True,
        },
    ]
    mocker.patch.object(table, "list_all", return_value=recipients)

    result = table.get_by_notification_type(
        NotificationRecipientRecord.SEND_ACCESS_REQUEST_NOTIFICATIONS
    )

    assert len(result) == 2
    assert all(
        r[NotificationRecipientRecord.SEND_ACCESS_REQUEST_NOTIFICATIONS] is True for r in result
    )


def test_get_by_notification_type_returns_empty_when_none_match(table, mocker):
    mocker.patch.object(
        table,
        "list_all",
        return_value=[
            {"id": "1", NotificationRecipientRecord.SEND_USAGE_REPORT_NOTIFICATIONS: False}
        ],
    )

    assert (
        table.get_by_notification_type(NotificationRecipientRecord.SEND_USAGE_REPORT_NOTIFICATIONS)
        == []
    )


def test_get_by_notification_type_excludes_missing_field(table, mocker):
    mocker.patch.object(table, "list_all", return_value=[{"id": "1", "email": "a@example.com"}])

    assert (
        table.get_by_notification_type(
            NotificationRecipientRecord.SEND_ACCESS_REQUEST_NOTIFICATIONS
        )
        == []
    )
