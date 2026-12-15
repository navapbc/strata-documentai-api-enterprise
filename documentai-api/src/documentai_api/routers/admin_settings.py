"""Admin settings router - super-admin only.

Manages runtime-configurable settings stored in SSM Parameter Store.
"""

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, status

from documentai_api.annotations import SuperAdminClaims
from documentai_api.config.env import get_env_config
from documentai_api.constants.api import ApiVisualizationTag
from documentai_api.constants.slack import WEBHOOK_URL_PREFIX
from documentai_api.logging import get_logger
from documentai_api.models.settings import (
    NotificationEmailsRequest,
    NotificationEmailsResponse,
    SlackConfigRequest,
    SlackConfigResponse,
)
from documentai_api.services import ssm as ssm_service
from documentai_api.utils.auth import verify_jwt_with_super_admin
from documentai_api.utils.email import (
    send_recipient_added_email,
    send_recipient_removed_email,
    send_test_notification,
)
from documentai_api.utils.slack import send_slack_message

logger = get_logger(__name__)

router = APIRouter(
    prefix="/v1/admin/settings",
    tags=[ApiVisualizationTag.ADMIN_USERS],
    dependencies=[Depends(verify_jwt_with_super_admin)],
)


def _get_param_name() -> str:
    param = get_env_config().admin_notification_emails_param
    if not param:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="ADMIN_NOTIFICATION_EMAILS_PARAM is not configured.",
        )
    return param


def _get_usage_report_emails_param() -> str:
    param = get_env_config().usage_report_emails_param
    if not param:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="USAGE_REPORT_EMAILS_PARAM is not configured.",
        )
    return param


def _get_email_list(param: str) -> NotificationEmailsResponse:
    try:
        raw = ssm_service.get_parameter(param)
        emails = [e.strip() for e in raw.split(",") if e.strip()]
    except ClientError as e:
        if e.response["Error"]["Code"] == "ParameterNotFound":
            return NotificationEmailsResponse(emails=[])
        logger.error(f"Failed to read email list: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to read email list.",
        ) from e
    return NotificationEmailsResponse(emails=emails)


def _put_email_list(param: str, emails: list[str]) -> NotificationEmailsResponse:
    try:
        if emails:
            ssm_service.put_parameter(param, ",".join(emails))
        else:
            ssm_service.delete_parameter(param)
    except Exception as e:
        logger.error(f"Failed to write email list: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to save email list.",
        ) from e
    return NotificationEmailsResponse(emails=list(emails))


def _test_email_list(param: str) -> dict[str, str | list[str]]:
    response = _get_email_list(param)
    if not response.emails:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No email addresses configured.",
        )
    for email in response.emails:
        send_test_notification(email)
    return {"status": "sent", "recipients": response.emails}


@router.get("/notification-emails")
async def get_notification_emails(claims: SuperAdminClaims) -> NotificationEmailsResponse:
    """Return the current list of admin notification email addresses."""
    param = _get_param_name()
    try:
        raw = ssm_service.get_parameter(param)
        emails = [e.strip() for e in raw.split(",") if e.strip()]
    except ClientError as e:
        if e.response["Error"]["Code"] == "ParameterNotFound":
            emails = []
        else:
            logger.error(f"Failed to read notification emails: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to read notification emails.",
            ) from e
    return NotificationEmailsResponse(emails=emails)


def _read_existing_emails(param: str) -> list[str] | None:
    """Current recipients, or None if they could not be read."""
    try:
        raw = ssm_service.get_parameter(param)
    except ClientError as e:
        if e.response["Error"]["Code"] == "ParameterNotFound":
            return []
        logger.warning(f"Could not read existing notification emails: {e}")
        return None
    except Exception:
        logger.warning("Could not read existing notification emails", exc_info=True)
        return None
    return [e.strip() for e in raw.split(",") if e.strip()]


def _notify_recipient_changes(previous: list[str] | None, emails: list[str]) -> None:
    """Email addresses that were added or removed. Skipped if the prior list is unknown.

    Addresses are compared case-insensitively. Never raises.
    """
    if previous is None:
        return
    previous_keys = {e.lower() for e in previous}
    current_keys = {e.lower() for e in emails}
    seen: set[str] = set()
    for email in emails:
        key = email.lower()
        if key in previous_keys or key in seen:
            continue
        seen.add(key)
        send_recipient_added_email(email)
    for email in previous:
        key = email.lower()
        if key in current_keys or key in seen:
            continue
        seen.add(key)
        send_recipient_removed_email(email)


@router.put("/notification-emails")
async def put_notification_emails(
    body: NotificationEmailsRequest,
    claims: SuperAdminClaims,
) -> NotificationEmailsResponse:
    """Replace the admin notification email list."""
    param = _get_param_name()
    previous = _read_existing_emails(param)
    try:
        if body.emails:
            # Comma-separated is a shared format: the cognito_post_confirmation job also reads
            # this parameter directly and splits on commas. Change both together.
            ssm_service.put_parameter(param, ",".join(body.emails))
        else:
            # SSM rejects empty values, so an empty list is stored as "no parameter".
            ssm_service.delete_parameter(param)
    except Exception as e:
        logger.error(f"Failed to write notification emails: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to save notification emails.",
        ) from e
    _notify_recipient_changes(previous, body.emails)
    return NotificationEmailsResponse(emails=list(body.emails))


def _get_slack_param_name() -> str:
    param = get_env_config().slack_config_param
    if not param:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="SLACK_CONFIG_PARAM is not configured.",
        )
    return param


def _webhook_hint(webhook_url: str) -> str | None:
    """Mask a webhook URL for display. Only the workspace and app ids are shown."""
    parts = webhook_url.removeprefix(WEBHOOK_URL_PREFIX).split("/")
    if len(parts) == 4 and parts[0] == "services":
        return f"{WEBHOOK_URL_PREFIX}services/{parts[1]}/{parts[2]}/••••••••"
    return None


@router.get("/slack-config")
async def get_slack_config(claims: SuperAdminClaims) -> SlackConfigResponse:
    """Return whether a Slack webhook is configured, without revealing it."""
    param = _get_slack_param_name()
    try:
        webhook_url = ssm_service.get_parameter(param)
    except ClientError as e:
        if e.response["Error"]["Code"] == "ParameterNotFound":
            return SlackConfigResponse(configured=False)
        logger.error(f"Failed to read Slack config: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to read Slack config.",
        ) from e
    if not webhook_url.startswith(WEBHOOK_URL_PREFIX):
        # e.g. a value saved by an older version of this setting
        logger.warning("Stored Slack config is not a webhook URL; treating as not configured")
        return SlackConfigResponse(configured=False)
    return SlackConfigResponse(configured=True, webhook_hint=_webhook_hint(webhook_url))


@router.put("/slack-config")
async def put_slack_config(
    body: SlackConfigRequest,
    claims: SuperAdminClaims,
) -> SlackConfigResponse:
    """Save the Slack incoming-webhook URL as a SecureString."""
    param = _get_slack_param_name()
    try:
        ssm_service.put_parameter(param, body.webhook_url, secure=True)
    except Exception as e:
        logger.error(f"Failed to write Slack config: {type(e).__name__}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to save Slack config.",
        ) from e
    return SlackConfigResponse(configured=True, webhook_hint=_webhook_hint(body.webhook_url))


@router.delete("/slack-config")
async def delete_slack_config(claims: SuperAdminClaims) -> SlackConfigResponse:
    """Remove the stored Slack webhook. Removing one that is not set is a no-op."""
    param = _get_slack_param_name()
    try:
        ssm_service.delete_parameter(param)
    except Exception as e:
        logger.error(f"Failed to delete Slack config: {type(e).__name__}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to remove Slack config.",
        ) from e
    return SlackConfigResponse(configured=False)


@router.post("/slack-config/test")
async def test_slack_config(claims: SuperAdminClaims) -> dict[str, str]:
    """Post a test message to the configured Slack webhook."""
    _get_slack_param_name()
    result = send_slack_message("Test notification from the DocumentAI admin console.")
    if result == "skipped":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Slack is not configured.",
        )
    if result == "failed":
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to post to Slack.",
        )
    return {"status": "sent"}


@router.post("/notification-emails/test")
async def test_notification_emails(claims: SuperAdminClaims) -> dict[str, str | list[str]]:
    """Send a test email to all configured notification addresses."""
    param = _get_param_name()
    try:
        raw = ssm_service.get_parameter(param)
        emails = [e.strip() for e in raw.split(",") if e.strip()]
    except ClientError as e:
        if e.response["Error"]["Code"] == "ParameterNotFound":
            emails = []
        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to read notification emails.",
            ) from e
    if not emails:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No notification emails configured.",
        )
    for email in emails:
        send_test_notification(email)
    return {"status": "sent", "recipients": emails}


@router.get("/usage-report-emails")
async def get_usage_report_emails(claims: SuperAdminClaims) -> NotificationEmailsResponse:
    """Return the current list of usage digest recipient addresses."""
    return _get_email_list(_get_usage_report_emails_param())


@router.put("/usage-report-emails")
async def put_usage_report_emails(
    body: NotificationEmailsRequest,
    claims: SuperAdminClaims,
) -> NotificationEmailsResponse:
    """Replace the usage digest recipient list."""
    return _put_email_list(_get_usage_report_emails_param(), body.emails)


@router.post("/usage-report-emails/test")
async def test_usage_report_emails(claims: SuperAdminClaims) -> dict[str, str | list[str]]:
    """Send a test email to all configured usage digest recipients."""
    return _test_email_list(_get_usage_report_emails_param())


__all__ = ["router"]
