"""Tests for utils/usage_digest.py."""

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError
from freezegun import freeze_time

BUCKET = "test-bucket"
YESTERDAY = "2026-06-14"
FROZEN_NOW = "2026-06-15 08:00:00"

_ACTIVE_DATA = {
    YESTERDAY: [
        {
            "tenant_id": "t1",
            "total_records": "5",
            "total_pages_received": "10",
            "total_estimated_cost": "0.05",
        },
    ]
}
_EMPTY_DATA: dict[str, list[dict[str, Any]]] = {}


def _precondition_failed() -> ClientError:
    return ClientError({"Error": {"Code": "PreconditionFailed", "Message": ""}}, "PutObject")


def _other_client_error() -> ClientError:
    return ClientError({"Error": {"Code": "NoSuchBucket", "Message": ""}}, "PutObject")


@pytest.fixture(autouse=True)
def ses_enabled(monkeypatch):
    monkeypatch.setenv("SES_ENABLED", "true")
    monkeypatch.setenv("SES_SENDER", "noreply@example.com")
    monkeypatch.setenv("APP_BASE_URL", "https://app.example.com")
    monkeypatch.setenv(
        "EMAIL_NOTIFICATION_RECIPIENTS_TABLE_NAME", "test-email-notification-recipients"
    )


@pytest.fixture
def mock_s3():
    s3 = MagicMock()
    with patch("documentai_api.utils.usage_digest.AWSClientFactory.get_s3_client", return_value=s3):
        yield s3


@pytest.fixture
def mock_recipients(mocker):
    return mocker.patch(
        "documentai_api.utils.usage_digest._get_recipients",
        return_value=["ops@example.com"],
    )


@pytest.fixture
def mock_send(mocker):
    return mocker.patch("documentai_api.utils.usage_digest.ses_service.send_email")


# ---------------------------------------------------------------------------
# skipped_not_configured
# ---------------------------------------------------------------------------


@freeze_time(FROZEN_NOW)
def test_skipped_when_ses_disabled(monkeypatch):
    monkeypatch.setenv("SES_ENABLED", "false")
    from documentai_api.utils.usage_digest import send_digest

    assert send_digest(BUCKET, _ACTIVE_DATA) == "skipped_not_configured"


@freeze_time(FROZEN_NOW)
def test_skipped_when_no_recipients(mocker, mock_s3):
    mocker.patch("documentai_api.utils.usage_digest._get_recipients", return_value=[])
    from documentai_api.utils.usage_digest import send_digest

    assert send_digest(BUCKET, _ACTIVE_DATA) == "skipped_not_configured"


# ---------------------------------------------------------------------------
# skipped_no_activity
# ---------------------------------------------------------------------------


@freeze_time(FROZEN_NOW)
def test_skipped_when_no_activity(mock_s3, mock_recipients):
    from documentai_api.utils.usage_digest import send_digest

    assert send_digest(BUCKET, _EMPTY_DATA) == "skipped_no_activity"
    mock_s3.put_object.assert_not_called()


@freeze_time(FROZEN_NOW)
def test_skipped_when_yesterday_has_zero_records(mock_s3, mock_recipients):
    from documentai_api.utils.usage_digest import send_digest

    data = {YESTERDAY: [{"tenant_id": "t1", "total_records": "0"}]}
    assert send_digest(BUCKET, data) == "skipped_no_activity"


# ---------------------------------------------------------------------------
# skipped_already_sent
# ---------------------------------------------------------------------------


@freeze_time(FROZEN_NOW)
def test_skipped_when_marker_already_exists(mock_s3, mock_recipients, mock_send):
    mock_s3.put_object.side_effect = _precondition_failed()
    from documentai_api.utils.usage_digest import send_digest

    assert send_digest(BUCKET, _ACTIVE_DATA) == "skipped_already_sent"
    mock_send.assert_not_called()


@freeze_time(FROZEN_NOW)
def test_force_resends_even_when_marker_exists(mock_s3, mock_recipients, mock_send):
    mock_s3.put_object.side_effect = _precondition_failed()
    from documentai_api.utils.usage_digest import send_digest

    assert send_digest(BUCKET, _ACTIVE_DATA, force=True) == "sent"
    mock_send.assert_called_once()


@freeze_time(FROZEN_NOW)
def test_force_does_not_delete_existing_marker_on_total_failure(
    mock_s3, mock_recipients, mock_send
):
    mock_send.side_effect = RuntimeError("SES down")
    from documentai_api.utils.usage_digest import send_digest

    assert send_digest(BUCKET, _ACTIVE_DATA, force=True) == "failed"
    mock_s3.delete_object.assert_not_called()


@freeze_time(FROZEN_NOW)
def test_force_records_marker_after_send(mock_s3, mock_recipients, mock_send):
    from documentai_api.utils.usage_digest import send_digest

    assert send_digest(BUCKET, _ACTIVE_DATA, force=True) == "sent"
    mock_s3.put_object.assert_called_once()


# ---------------------------------------------------------------------------
# sent
# ---------------------------------------------------------------------------


@freeze_time(FROZEN_NOW)
def test_sent_happy_path(mock_s3, mock_recipients, mock_send):
    from documentai_api.utils.usage_digest import send_digest

    assert send_digest(BUCKET, _ACTIVE_DATA) == "sent"
    mock_s3.put_object.assert_called_once()
    mock_send.assert_called_once()


@freeze_time(FROZEN_NOW)
def test_sent_calls_send_for_each_recipient(mock_s3, mocker, mock_send):
    mocker.patch(
        "documentai_api.utils.usage_digest._get_recipients",
        return_value=["a@example.com", "b@example.com"],
    )
    from documentai_api.utils.usage_digest import send_digest

    assert send_digest(BUCKET, _ACTIVE_DATA) == "sent"
    assert mock_send.call_count == 2


# ---------------------------------------------------------------------------
# failed — per-recipient error handling
# ---------------------------------------------------------------------------


@freeze_time(FROZEN_NOW)
def test_failed_one_bad_recipient_still_sends_to_others(mock_s3, mocker, mock_send):
    mocker.patch(
        "documentai_api.utils.usage_digest._get_recipients",
        return_value=["bad@example.com", "good@example.com"],
    )
    mock_send.side_effect = [RuntimeError("SES rejected"), None]
    from documentai_api.utils.usage_digest import send_digest

    assert send_digest(BUCKET, _ACTIVE_DATA) == "failed"
    assert mock_send.call_count == 2


@freeze_time(FROZEN_NOW)
def test_partial_failure_keeps_marker_to_avoid_duplicates(mock_s3, mocker, mock_send):
    mocker.patch(
        "documentai_api.utils.usage_digest._get_recipients",
        return_value=["bad@example.com", "good@example.com"],
    )
    mock_send.side_effect = [RuntimeError("SES rejected"), None]
    from documentai_api.utils.usage_digest import send_digest

    assert send_digest(BUCKET, _ACTIVE_DATA) == "failed"
    mock_s3.delete_object.assert_not_called()


@freeze_time(FROZEN_NOW)
def test_total_failure_deletes_marker_for_retry(mock_s3, mock_recipients, mock_send):
    mock_send.side_effect = RuntimeError("SES down")
    from documentai_api.utils.usage_digest import send_digest

    assert send_digest(BUCKET, _ACTIVE_DATA) == "failed"
    mock_s3.delete_object.assert_called_once()


@freeze_time(FROZEN_NOW)
def test_failed_returns_failed_even_when_marker_delete_also_fails(
    mock_s3, mock_recipients, mock_send
):
    mock_send.side_effect = RuntimeError("SES down")
    mock_s3.delete_object.side_effect = RuntimeError("S3 down too")
    from documentai_api.utils.usage_digest import send_digest

    assert send_digest(BUCKET, _ACTIVE_DATA) == "failed"


# ---------------------------------------------------------------------------
# never raises
# ---------------------------------------------------------------------------


@freeze_time(FROZEN_NOW)
def test_never_raises_on_unexpected_exception(mock_s3, mock_recipients):
    mock_s3.put_object.side_effect = _other_client_error()
    from documentai_api.utils.usage_digest import send_digest

    assert send_digest(BUCKET, _ACTIVE_DATA) == "failed"


# ---------------------------------------------------------------------------
# formatting and content
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, "$0.00"),
        (3.654993565, "$3.65"),
        (11.9142, "$11.91"),
        (1234.5, "$1,234.50"),
        (0.2293, "$0.23"),
        (0.004, "$0.0040"),
    ],
)
def test_format_cost(value, expected):
    from documentai_api.utils.usage_digest import _format_cost

    assert _format_cost(value) == expected


@freeze_time(FROZEN_NOW)
def test_email_content_uses_readable_date_footer_and_ui_font(mock_s3, mock_recipients, mock_send):
    from documentai_api.utils.usage_digest import send_digest

    data = {
        YESTERDAY: [
            {
                "tenant_id": "t1",
                "total_records": "1200",
                "total_pages_received": "3400",
                "total_estimated_cost": "1234.5",
            }
        ]
    }

    assert send_digest(BUCKET, data) == "sent"

    kwargs = mock_send.call_args.kwargs
    assert kwargs["subject"] == "DocumentAI daily digest - Jun 14, 2026"
    html = kwargs["html_body"]
    assert "Sunday, June 14, 2026" in html
    assert "Activity on Jun 14" in html
    assert "Yesterday" not in html
    assert "1,200" in html
    assert "3,400" in html
    assert "$1,234.50*" in html
    assert "Est. cost*" in html
    assert "* Costs are estimates based on model pricing at time of processing." in html
    assert "Plus Jakarta Sans" in html
    assert "usage digest list" in html
    text = kwargs["text_body"]
    assert "Sunday, June 14, 2026" in text
    assert "1,200 documents" in text
    assert "$1,234.50* est. cost" in text
    assert "* Costs are estimates based on model pricing" in text
    assert "usage digest list" in text
