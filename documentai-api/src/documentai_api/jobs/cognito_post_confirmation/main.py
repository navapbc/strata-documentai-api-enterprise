"""Post-confirmation job: send access request emails."""

from typing import Any

from documentai_api.logging import get_logger
from documentai_api.schemas.notification_recipients import (
    NotificationRecipientRecord,
    NotificationRecipientsTable,
)
from documentai_api.utils.email import (
    send_access_request_admin_notification,
    send_access_request_confirmation,
)

logger = get_logger(__name__)

_recipients_table = NotificationRecipientsTable()


def _get_admin_notification_emails() -> list[str]:
    try:
        return [
            r[NotificationRecipientRecord.EMAIL]
            for r in _recipients_table.get_by_notification_type(
                NotificationRecipientRecord.SEND_ACCESS_REQUEST_NOTIFICATIONS
            )
        ]
    except Exception:
        logger.exception("Failed to read admin notification recipients from DDB")
        raise


def main(event: dict[str, Any]) -> None:
    user_email = event["request"]["userAttributes"].get("email", "")

    if not user_email:
        logger.warning("No email in post-confirmation event, skipping")
        return

    confirmation_status = send_access_request_confirmation(user_email)
    logger.info(f"Access request confirmation: {confirmation_status}")

    admin_emails = _get_admin_notification_emails()
    for i, admin_email in enumerate(admin_emails, 1):
        status = send_access_request_admin_notification(user_email, admin_email)
        logger.info(f"Admin notification {i}/{len(admin_emails)}: {status}")
