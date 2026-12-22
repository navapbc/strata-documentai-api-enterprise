"""Admin settings router - super-admin only.

Manages runtime-configurable settings stored in SSM Parameter Store (Slack, usage
digest send time) and the notification_recipients DynamoDB table (email notification
preferences).
"""

from typing import Any

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, status

from documentai_api.annotations import IsHideSensitiveData, SuperAdminClaims
from documentai_api.constants.api import ApiVisualizationTag
from documentai_api.constants.slack import WEBHOOK_URL_PREFIX
from documentai_api.logging import get_logger
from documentai_api.models.settings import (
    EmailNotificationRecipientRequest,
    EmailNotificationRecipientResponse,
    SlackConfigRequest,
    SlackConfigResponse,
    UsageDigestSchedule,
)
from documentai_api.schemas.notification_recipients import NotificationRecipientsTable
from documentai_api.services import ssm as ssm_service
from documentai_api.utils.auth import verify_jwt_with_super_admin
from documentai_api.utils.digest_schedule import (
    get_digest_schedule,
    put_digest_schedule,
    schedule_param_name,
)
from documentai_api.utils.email import (
    send_recipient_added_email,
    send_recipient_removed_email,
    send_test_notification,
)
from documentai_api.utils.sensitive_data_mask import mask_email
from documentai_api.utils.slack import send_slack_message

logger = get_logger(__name__)

router = APIRouter(
    prefix="/v1/admin/settings",
    tags=[ApiVisualizationTag.ADMIN_USERS],
    dependencies=[Depends(verify_jwt_with_super_admin)],
)

_recipients_table = NotificationRecipientsTable()


def _get_slack_param_name() -> str:
    from documentai_api.config.env import get_env_config

    param = get_env_config().slack_config_param
    if not param:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="SLACK_CONFIG_PARAM is not configured.",
        )
    return param


def _webhook_hint(webhook_url: str) -> str | None:
    parts = webhook_url.removeprefix(WEBHOOK_URL_PREFIX).split("/")
    if len(parts) == 4 and parts[0] == "services":
        return f"{WEBHOOK_URL_PREFIX}services/{parts[1]}/{parts[2]}/••••••••"
    return None


##############################################################################
# Notification recipients
##############################################################################


def _recipient_response(
    item: dict[str, Any], is_hide_sensitive_data: bool
) -> EmailNotificationRecipientResponse:
    """Build a recipient response, swapping in a stable fake address when data is hidden."""
    if is_hide_sensitive_data:
        item = {**item, "email": mask_email(item["email"])}
    return EmailNotificationRecipientResponse(**item)


@router.get("/notification-recipients")
async def list_notification_recipients(
    claims: SuperAdminClaims,
    is_hide_sensitive_data: IsHideSensitiveData,
) -> list[EmailNotificationRecipientResponse]:
    """Return all notification recipients and their preferences."""
    # A table scan has no stable order, so sort by email for a deterministic response.
    items = sorted(_recipients_table.list_all(), key=lambda item: item["email"])
    return [_recipient_response(item, is_hide_sensitive_data) for item in items]


@router.post("/notification-recipients", status_code=status.HTTP_201_CREATED)
async def create_notification_recipient(
    body: EmailNotificationRecipientRequest,
    claims: SuperAdminClaims,
    is_hide_sensitive_data: IsHideSensitiveData,
) -> EmailNotificationRecipientResponse:
    """Add a new notification recipient."""
    try:
        item = _recipients_table.create_recipient(
            email=body.email,
            send_access_request_notifications=body.send_access_request_notifications,
            send_usage_report_notifications=body.send_usage_report_notifications,
            digest_frequency=body.digest_frequency,
            digest_day=body.digest_day,
        )
    except ValueError as err:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A recipient with that email address already exists.",
        ) from err
    send_recipient_added_email(body.email)
    return _recipient_response(item, is_hide_sensitive_data)


@router.put("/notification-recipients/{recipient_id}")
async def update_notification_recipient(
    recipient_id: str,
    body: EmailNotificationRecipientRequest,
    claims: SuperAdminClaims,
    is_hide_sensitive_data: IsHideSensitiveData,
) -> EmailNotificationRecipientResponse:
    """Update a recipient's notification preferences."""
    existing = _recipients_table.get(recipient_id)
    if not existing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recipient not found.")
    item = _recipients_table.update(
        recipient_id,
        sendAccessRequestNotifications=body.send_access_request_notifications,
        sendUsageReportNotifications=body.send_usage_report_notifications,
        digestFrequency=body.digest_frequency,
        digestDay=body.digest_day,
    )
    return _recipient_response(item, is_hide_sensitive_data)


@router.delete("/notification-recipients/{recipient_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_notification_recipient(
    recipient_id: str,
    claims: SuperAdminClaims,
) -> None:
    """Remove a recipient entirely."""
    existing = _recipients_table.get(recipient_id)
    if not existing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recipient not found.")
    _recipients_table.delete(recipient_id)
    send_recipient_removed_email(existing["email"])


@router.post("/notification-recipients/{recipient_id}/test")
async def test_notification_recipient(
    recipient_id: str,
    claims: SuperAdminClaims,
    is_hide_sensitive_data: IsHideSensitiveData,
) -> dict[str, str]:
    """Send a test email to a configured recipient."""
    existing = _recipients_table.get(recipient_id)
    if not existing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recipient not found.")
    send_test_notification(existing["email"])
    recipient = mask_email(existing["email"]) if is_hide_sensitive_data else existing["email"]
    return {"status": "sent", "recipient": recipient}


##############################################################################
# Slack config
##############################################################################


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


##############################################################################
# Usage digest schedule
##############################################################################


@router.get("/usage-digest-schedule")
async def get_usage_digest_schedule(claims: SuperAdminClaims) -> UsageDigestSchedule:
    """Return the local time the daily usage digest is sent, or the default if none is saved."""
    try:
        return get_digest_schedule()
    except Exception as e:
        logger.error(f"Failed to read usage digest schedule: {type(e).__name__}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to read usage digest schedule.",
        ) from e


@router.put("/usage-digest-schedule")
async def put_usage_digest_schedule(
    body: UsageDigestSchedule,
    claims: SuperAdminClaims,
) -> UsageDigestSchedule:
    """Save the local hour and time zone the daily usage digest is sent at."""
    if not schedule_param_name():
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="SSM_PREFIX is not configured.",
        )
    try:
        put_digest_schedule(body)
    except Exception as e:
        logger.error(f"Failed to write usage digest schedule: {type(e).__name__}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to save usage digest schedule.",
        ) from e
    return body


__all__ = ["router"]
