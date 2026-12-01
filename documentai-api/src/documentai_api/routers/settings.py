"""Settings router - super-admin only.

Manages runtime-configurable settings stored in SSM Parameter Store.
Currently: admin notification email addresses for new signup alerts.
"""

import re

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, field_validator

from documentai_api.annotations import SuperAdminClaims
from documentai_api.config.env import get_env_config
from documentai_api.constants.api import ApiVisualizationTag
from documentai_api.logging import get_logger
from documentai_api.services import ssm as ssm_service
from documentai_api.utils.auth import verify_jwt_with_super_admin

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

logger = get_logger(__name__)

router = APIRouter(
    prefix="/v1/admin/settings",
    tags=[ApiVisualizationTag.ADMIN_USERS],
    dependencies=[Depends(verify_jwt_with_super_admin)],
)


class NotificationEmailsResponse(BaseModel):
    emails: list[str]


class NotificationEmailsRequest(BaseModel):
    emails: list[str]

    @field_validator("emails", mode="before")
    @classmethod
    def validate_emails(cls, v: list[str]) -> list[str]:
        for email in v:
            if not _EMAIL_RE.match(email):
                raise ValueError(f"Invalid email address: {email!r}")
        return v


def _get_param_name() -> str:
    param = get_env_config().admin_notification_emails_param
    if not param:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="ADMIN_NOTIFICATION_EMAILS_PARAM is not configured.",
        )
    return param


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


@router.put("/notification-emails")
async def put_notification_emails(
    body: NotificationEmailsRequest,
    claims: SuperAdminClaims,
) -> NotificationEmailsResponse:
    """Replace the admin notification email list."""
    param = _get_param_name()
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
    return NotificationEmailsResponse(emails=list(body.emails))


__all__ = ["router"]
