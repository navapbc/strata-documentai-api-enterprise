"""Post-confirmation job: send access request emails."""

from typing import Any

from documentai_api.config.env import get_env_config
from documentai_api.logging import get_logger
from documentai_api.services import ssm as ssm_service
from documentai_api.utils.email import (
    send_access_request_admin_notification,
    send_access_request_confirmation,
)

logger = get_logger(__name__)


def _get_admin_notification_emails() -> list[str]:
    config = get_env_config()
    if not config.admin_notification_emails_param:
        return []

    try:
        raw = ssm_service.get_parameter(config.admin_notification_emails_param)
        return [e.strip() for e in raw.split(",") if e.strip()]
    except Exception:
        logger.warning("Failed to read admin notification emails from SSM")
        return []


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
