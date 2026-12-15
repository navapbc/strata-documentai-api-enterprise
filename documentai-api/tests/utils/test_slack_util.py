"""Tests for utils.slack.send_slack_message."""

import pytest
from botocore.exceptions import ClientError

from documentai_api.utils import slack as slack_util

WEBHOOK = "https://hooks.slack.com/services/T0123ABCD/B0456EFGH/secret"


@pytest.fixture
def slack_param(monkeypatch):
    monkeypatch.setenv("SLACK_CONFIG_PARAM", "/docai/dev/slack-config")


def test_skipped_when_param_not_configured(monkeypatch, mocker):
    monkeypatch.delenv("SLACK_CONFIG_PARAM", raising=False)
    mock_post = mocker.patch("documentai_api.utils.slack.slack_service.post_webhook")

    assert slack_util.send_slack_message("hi") == "skipped"
    mock_post.assert_not_called()


def test_skipped_when_parameter_not_found(mocker, slack_param):
    error = ClientError({"Error": {"Code": "ParameterNotFound", "Message": ""}}, "GetParameter")
    mocker.patch("documentai_api.utils.slack.ssm_service.get_parameter", side_effect=error)

    assert slack_util.send_slack_message("hi") == "skipped"


def test_sent_posts_to_stored_webhook(mocker, slack_param):
    mocker.patch("documentai_api.utils.slack.ssm_service.get_parameter", return_value=WEBHOOK)
    mock_post = mocker.patch("documentai_api.utils.slack.slack_service.post_webhook")

    assert slack_util.send_slack_message("hi") == "sent"
    mock_post.assert_called_once_with(WEBHOOK, "hi")


def test_failed_when_post_raises_and_never_raises(mocker, slack_param):
    mocker.patch("documentai_api.utils.slack.ssm_service.get_parameter", return_value=WEBHOOK)
    mocker.patch(
        "documentai_api.utils.slack.slack_service.post_webhook", side_effect=OSError(WEBHOOK)
    )

    assert slack_util.send_slack_message("hi") == "failed"


def test_failed_when_ssm_read_errors(mocker, slack_param):
    error = ClientError({"Error": {"Code": "AccessDeniedException", "Message": ""}}, "GetParameter")
    mocker.patch("documentai_api.utils.slack.ssm_service.get_parameter", side_effect=error)

    assert slack_util.send_slack_message("hi") == "failed"


def test_skipped_when_stored_value_is_not_a_webhook_url(mocker, slack_param):
    legacy = '{"slack": {"team_id": "T1"}}'
    mocker.patch("documentai_api.utils.slack.ssm_service.get_parameter", return_value=legacy)
    mock_post = mocker.patch("documentai_api.utils.slack.slack_service.post_webhook")

    assert slack_util.send_slack_message("hi") == "skipped"
    mock_post.assert_not_called()
