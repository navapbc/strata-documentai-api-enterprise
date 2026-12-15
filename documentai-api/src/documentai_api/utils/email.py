"""Email utilities - transactional email senders."""

from __future__ import annotations

from email.utils import formataddr
from pathlib import Path
from typing import Any, Literal

from jinja2 import Environment, FileSystemLoader, select_autoescape

from documentai_api.config.env import get_env_config
from documentai_api.constants.email import SENDER_DISPLAY_NAME, EmailTemplate
from documentai_api.logging import get_logger
from documentai_api.services import cognito as cognito_service
from documentai_api.services import ses as ses_service

logger = get_logger(__name__)

EmailStatus = Literal["sent", "skipped", "failed"]

_jinja_env = Environment(
    loader=FileSystemLoader(Path(__file__).parent.parent / "templates" / "email"),
    autoescape=select_autoescape(["html"]),
)


def _render(template_name: str, **kwargs: Any) -> str:
    return _jinja_env.get_template(template_name).render(**kwargs)


def send_access_request_confirmation(user_email: str) -> EmailStatus:
    """Send a 'we received your request' email to the new user. Best-effort, never raises."""
    config = get_env_config()
    if not config.ses_enabled:
        return "skipped"
    if not config.ses_sender:
        return "skipped"
    try:
        ses_service.send_email(
            sender=formataddr((SENDER_DISPLAY_NAME, config.ses_sender)),
            recipient=user_email,
            subject="We received your access request",
            html_body=_render(
                EmailTemplate.ACCESS_REQUEST_CONFIRMATION, app_base_url=config.app_base_url
            ),
            text_body=(
                "We received your request to access the DocumentAI admin console. "
                "An administrator will review your request and you'll be notified when approved."
            ),
        )
        return "sent"
    except Exception:
        logger.exception("Failed to send access request confirmation")
        return "failed"


def send_access_request_admin_notification(user_email: str, admin_email: str) -> EmailStatus:
    """Notify a single admin of a new access request. Best-effort, never raises."""
    config = get_env_config()
    if not config.ses_enabled:
        return "skipped"
    if not config.ses_sender:
        return "skipped"
    try:
        admin_users_url = f"{config.app_base_url.rstrip('/')}/#users"
        ses_service.send_email(
            sender=formataddr((SENDER_DISPLAY_NAME, config.ses_sender)),
            recipient=admin_email,
            subject=f"New access request from {user_email}",
            html_body=_render(
                EmailTemplate.ACCESS_REQUEST_ADMIN_NOTIFICATION,
                user_email=user_email,
                app_base_url=config.app_base_url,
                admin_users_url=admin_users_url,
            ),
            text_body=(
                f"{user_email} has requested access to the DocumentAI admin console. "
                f"Review at {admin_users_url}"
            ),
        )
        return "sent"
    except Exception:
        logger.exception("Failed to send access request admin notification")
        return "failed"


def send_recipient_added_email(recipient: str) -> EmailStatus:
    """Tell an address it was added as a signup notification recipient. Never raises."""
    config = get_env_config()
    if not config.ses_enabled:
        return "skipped"
    if not config.ses_sender:
        return "skipped"
    try:
        admin_users_url = f"{config.app_base_url.rstrip('/')}/#users"
        ses_service.send_email(
            sender=formataddr((SENDER_DISPLAY_NAME, config.ses_sender)),
            recipient=recipient,
            subject="Added as a DocumentAI signup notification recipient",
            html_body=_render(
                EmailTemplate.NOTIFICATION_RECIPIENT_ADDED,
                app_base_url=config.app_base_url,
                admin_users_url=admin_users_url,
            ),
            text_body=(
                "Your email address has been added as a recipient of signup notifications for "
                "the DocumentAI admin console. Going forward, you will receive a message each "
                "time a new user requests access and is awaiting administrator approval. "
                f"Pending requests may be reviewed at {admin_users_url}"
            ),
        )
        return "sent"
    except Exception:
        logger.exception("Failed to send recipient-added email")
        return "failed"


def send_recipient_removed_email(recipient: str) -> EmailStatus:
    """Tell an address it was removed from signup notifications. Never raises."""
    config = get_env_config()
    if not config.ses_enabled:
        return "skipped"
    if not config.ses_sender:
        return "skipped"
    try:
        ses_service.send_email(
            sender=formataddr((SENDER_DISPLAY_NAME, config.ses_sender)),
            recipient=recipient,
            subject="Removed as a DocumentAI signup notification recipient",
            html_body=_render(
                EmailTemplate.NOTIFICATION_RECIPIENT_REMOVED, app_base_url=config.app_base_url
            ),
            text_body=(
                "Your email address has been removed from the list of signup notification "
                "recipients for the DocumentAI admin console. No further signup notifications "
                "will be sent to this address."
            ),
        )
        return "sent"
    except Exception:
        logger.exception("Failed to send recipient-removed email")
        return "failed"


def send_test_notification(recipient: str) -> EmailStatus:
    """Send a test email to verify SES delivery. Best-effort, never raises."""
    config = get_env_config()
    if not config.ses_enabled:
        return "skipped"
    if not config.ses_sender:
        return "skipped"
    try:
        ses_service.send_email(
            sender=formataddr((SENDER_DISPLAY_NAME, config.ses_sender)),
            recipient=recipient,
            subject="DocumentAI test notification",
            html_body="<p>This is a test notification from the DocumentAI admin console.</p>",
            text_body="This is a test notification from the DocumentAI admin console.",
        )
        return "sent"
    except Exception:
        logger.exception("Failed to send test notification")
        return "failed"


def send_approval_email(username: str) -> EmailStatus:
    """Look up the user's email and send an account-approved notification.

    Best-effort: any failure (Cognito lookup or SES send) is logged and swallowed
    so a transient error never rolls back an already-applied approval.
    """
    config = get_env_config()
    if not config.ses_enabled:
        logger.info("SES not enabled, skipping approval email")
        return "skipped"
    if not config.ses_sender:
        logger.warning("ses_sender not configured, skipping approval email")
        return "skipped"

    try:
        recipient = cognito_service.get_user_email(username)
        if not recipient:
            logger.info("No email address found for user, skipping approval email")
            return "skipped"

        html_body = _render(EmailTemplate.USER_APPROVAL, app_base_url=config.app_base_url)
        text_body = (
            "Welcome to DocumentAI. Your admin console account has been approved. "
            f"You can now sign in at {config.app_base_url}."
        )

        ses_service.send_email(
            sender=formataddr((SENDER_DISPLAY_NAME, config.ses_sender)),
            recipient=recipient,
            subject="Your account has been approved",
            html_body=html_body,
            text_body=text_body,
        )
        logger.info("Approval email sent")
        return "sent"
    except Exception:
        logger.exception("Failed to send approval email")
        return "failed"
