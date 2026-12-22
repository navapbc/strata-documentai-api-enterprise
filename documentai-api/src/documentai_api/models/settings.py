import re
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator

from documentai_api.constants.email import DigestFrequency
from documentai_api.constants.patterns import EMAIL_PATTERN
from documentai_api.constants.slack import WEBHOOK_URL_PREFIX
from documentai_api.models.base import BaseApiResponse, CamelCaseResponse
from documentai_api.schemas.notification_recipients import NotificationRecipientRecord

_EMAIL_RE = re.compile(EMAIL_PATTERN)


class EmailNotificationRecipientResponse(BaseApiResponse):
    id: str
    email: str
    send_access_request_notifications: bool = False
    send_usage_report_notifications: bool = False
    digest_frequency: DigestFrequency = DigestFrequency.DAILY
    digest_day: int | None = None


class EmailNotificationRecipientRequest(CamelCaseResponse):
    email: str
    # New recipients receive both notification types unless the caller says otherwise.
    send_access_request_notifications: bool = True
    send_usage_report_notifications: bool = True
    digest_frequency: DigestFrequency = DigestFrequency.DAILY
    # validate_default so a weekly request with no day gets the Monday default below
    digest_day: int | None = Field(default=None, validate_default=True)

    @field_validator("digest_day", mode="after")
    @classmethod
    def validate_digest_day(cls, v: int | None, info: Any) -> int | None:
        frequency = info.data.get("digest_frequency")
        if frequency == DigestFrequency.WEEKLY:
            if v is None:
                return 0  # default to Monday
            if not 0 <= v <= 6:
                raise ValueError("digest_day must be 0-6 (Monday-Sunday) for weekly frequency")
        else:
            if v is not None:
                raise ValueError("digest_day is only valid for weekly frequency")
        return v

    @field_validator(NotificationRecipientRecord.EMAIL, mode="before")
    @classmethod
    def validate_email(cls, v: str) -> str:
        if not _EMAIL_RE.match(v):
            raise ValueError(f"Invalid email address: {v!r}")
        return v.strip().lower()


class SlackConfigRequest(BaseModel):
    webhook_url: str = Field(max_length=200)

    @field_validator("webhook_url")
    @classmethod
    def validate_webhook_url(cls, v: str) -> str:
        v = v.strip()
        if not v.startswith(WEBHOOK_URL_PREFIX):
            raise ValueError(f"Webhook URL must start with {WEBHOOK_URL_PREFIX}")
        return v


class SlackConfigResponse(BaseModel):
    """Never includes the webhook URL itself: it is a secret."""

    configured: bool
    webhook_hint: str | None = None


class UsageDigestSchedule(BaseModel):
    """Local hour (0-23) in an IANA time zone at which the daily usage digest is sent."""

    hour: int = Field(ge=0, le=23)
    timezone: str = Field(max_length=64)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, v: str) -> str:
        v = v.strip()
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as e:
            raise ValueError(f"Unknown time zone: {v!r}") from e
        return v
