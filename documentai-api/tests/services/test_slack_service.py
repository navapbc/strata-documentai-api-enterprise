"""Tests for services.slack.post_webhook."""

import json

import pytest

from documentai_api.services import slack as slack_service

WEBHOOK = "https://hooks.slack.com/services/T0123ABCD/B0456EFGH/secret"


def test_posts_json_text_to_webhook(mocker):
    mock_urlopen = mocker.patch("documentai_api.services.slack.urllib.request.urlopen")

    slack_service.post_webhook(WEBHOOK, "hello")

    request = mock_urlopen.call_args.args[0]
    assert request.full_url == WEBHOOK
    assert request.get_method() == "POST"
    assert json.loads(request.data) == {"text": "hello"}
    assert mock_urlopen.call_args.kwargs["timeout"] == 5


def test_rejects_non_slack_url(mocker):
    mock_urlopen = mocker.patch("documentai_api.services.slack.urllib.request.urlopen")

    with pytest.raises(ValueError, match="Slack"):
        slack_service.post_webhook("https://example.com/hook", "hello")

    mock_urlopen.assert_not_called()
