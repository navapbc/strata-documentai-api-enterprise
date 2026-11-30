"""Email utilities - transactional email senders."""

from __future__ import annotations

from email.utils import formataddr
from pathlib import Path
from typing import Literal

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


def _render(template_name: str, **kwargs: str) -> str:
    return _jinja_env.get_template(template_name).render(**kwargs)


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
