import re

from pydantic import BaseModel, Field, field_validator

from documentai_api.constants.slack import WEBHOOK_URL_PREFIX

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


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
