"""Slack incoming-webhook transport."""

import json
import urllib.request

from documentai_api.constants.slack import WEBHOOK_URL_PREFIX

_TIMEOUT_SECONDS = 5


def post_webhook(webhook_url: str, text: str) -> None:
    """POST a text message to a Slack incoming webhook. Raises on any failure."""
    if not webhook_url.startswith(WEBHOOK_URL_PREFIX):
        raise ValueError("Not a Slack incoming webhook URL")
    request = urllib.request.Request(
        webhook_url,
        data=json.dumps({"text": text}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    # Non-2xx responses raise urllib.error.HTTPError.
    with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
        response.read()
