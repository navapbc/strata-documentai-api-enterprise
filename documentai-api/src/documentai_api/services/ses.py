"""SES email service methods."""

from __future__ import annotations

from typing import TYPE_CHECKING

from documentai_api.services.aws_client_factory import AWSClientFactory

if TYPE_CHECKING:
    from mypy_boto3_ses.type_defs import SendEmailResponseTypeDef


def send_email(
    sender: str,
    recipient: str,
    subject: str,
    html_body: str,
    text_body: str | None = None,
) -> SendEmailResponseTypeDef:
    """Send an email via SES."""
    client = AWSClientFactory.get_ses_client()
    return client.send_email(
        Source=sender,
        Destination={"ToAddresses": [recipient]},
        Message={
            "Subject": {"Data": subject},
            "Body": {
                "Html": {"Data": html_body},
                **({"Text": {"Data": text_body}} if text_body else {}),
            },
        },
    )
