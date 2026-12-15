"""Slack utilities - post notifications through the configured incoming webhook."""

from __future__ import annotations

from typing import Literal

from botocore.exceptions import ClientError

from documentai_api.config.env import get_env_config
from documentai_api.constants.slack import WEBHOOK_URL_PREFIX
from documentai_api.logging import get_logger
from documentai_api.services import slack as slack_service
from documentai_api.services import ssm as ssm_service

logger = get_logger(__name__)

SlackStatus = Literal["sent", "skipped", "failed"]


def send_slack_message(text: str) -> SlackStatus:
    """Post a message to the configured Slack webhook. Best-effort, never raises."""
    param = get_env_config().slack_config_param
    if not param:
        return "skipped"
    try:
        webhook_url = ssm_service.get_parameter(param)
    except ClientError as e:
        if e.response["Error"]["Code"] == "ParameterNotFound":
            return "skipped"
        logger.exception("Failed to read Slack webhook parameter")
        return "failed"
    except Exception:
        logger.exception("Failed to read Slack webhook parameter")
        return "failed"
    if not webhook_url.startswith(WEBHOOK_URL_PREFIX):
        logger.warning("Stored Slack config is not a webhook URL; skipping message")
        return "skipped"
    try:
        slack_service.post_webhook(webhook_url, text)
        return "sent"
    except Exception:
        # Never log the exception message: urllib errors can include the webhook URL.
        logger.error("Failed to post Slack message")
        return "failed"
