"""Schema for the email_notification_recipients DynamoDB table."""

import uuid
from typing import Any

from documentai_api.utils.base_crud_table import BaseCrudTable

_EMAIL_GSI = "EmailIndex"


class NotificationRecipientRecord:
    """Field names for the email_notification_recipients DynamoDB table."""

    ID = "id"
    EMAIL = "email"
    SEND_ACCESS_REQUEST_NOTIFICATIONS = "sendAccessRequestNotifications"
    SEND_USAGE_REPORT_NOTIFICATIONS = "sendUsageReportNotifications"
    DIGEST_FREQUENCY = "digestFrequency"
    DIGEST_DAY = "digestDay"
    CREATED_AT = "createdAt"
    UPDATED_AT = "updatedAt"


class NotificationRecipientsTable(BaseCrudTable):
    table_name_env = "email_notification_recipients_table_name"
    pk_field = NotificationRecipientRecord.ID
    active_field = ""  # hard-delete only; no soft-delete needed
    created_field = NotificationRecipientRecord.CREATED_AT
    updated_field = NotificationRecipientRecord.UPDATED_AT

    def create_recipient(
        self,
        email: str,
        send_access_request_notifications: bool,
        send_usage_report_notifications: bool,
        digest_frequency: str = "daily",
        digest_day: int | None = None,
    ) -> dict[str, Any]:
        """Create a new recipient, raising ValueError if the email already exists."""
        if self.get_by_email(email):
            raise ValueError(f"Recipient already exists: {email}")
        item: dict[str, Any] = {
            NotificationRecipientRecord.ID: str(uuid.uuid4()),
            NotificationRecipientRecord.EMAIL: email,
            NotificationRecipientRecord.SEND_ACCESS_REQUEST_NOTIFICATIONS: send_access_request_notifications,
            NotificationRecipientRecord.SEND_USAGE_REPORT_NOTIFICATIONS: send_usage_report_notifications,
            NotificationRecipientRecord.DIGEST_FREQUENCY: digest_frequency,
        }
        if digest_day is not None:
            item[NotificationRecipientRecord.DIGEST_DAY] = digest_day
        return self.create(item, check_exists=False)

    def get_by_email(self, email: str) -> dict[str, Any] | None:
        """Look up a recipient by email address via the EmailIndex GSI."""
        from boto3.dynamodb.conditions import Key

        items, _ = self.query(
            key_condition=Key(NotificationRecipientRecord.EMAIL).eq(email),
            index_name=_EMAIL_GSI,
            limit=1,
        )
        return items[0] if items else None

    def get_by_notification_type(self, field: str) -> list[dict[str, Any]]:
        """Return all recipients where the given notification bool is True."""
        return [r for r in self.list_all() if r.get(field) is True]

    def list_all(self, active_only: bool = False) -> list[dict[str, Any]]:
        return super().list_all(active_only=False)
