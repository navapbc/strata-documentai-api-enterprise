"""Tests for utils/usage_digest.py."""

import pytest

from documentai_api.dtos.usage_stats import UsageStats
from documentai_api.utils.usage_digest import DigestData, _render, send_usage_digest_email

_MODULE = "documentai_api.utils.usage_digest"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("SES_SENDER", "noreply@example.com")
    monkeypatch.setenv("APP_BASE_URL", "https://app.example.com")


def _data(date: str = "2026-12-15", records: int = 10, pages: int = 12) -> DigestData:
    stats = UsageStats(total_records=records, total_pages_received=pages)
    return DigestData(date=date, day=stats, month_to_date=stats, tenants=[])


def test_render_produces_html_and_text():
    subject, html, text = _render(_data())
    assert "Dec 15, 2026" in subject
    assert "<!DOCTYPE html>" in html or "<html" in html
    assert "Daily usage for" in text


def test_render_uses_usage_digest_template():
    """Rendered HTML comes from the usage_digest template, not another email template."""
    _, html, _ = _render(_data())
    assert "https://app.example.com/#usage" in html


def test_render_no_month_row_on_first_of_month():
    _, html, text = _render(_data(date="2026-12-01"))
    assert "Month to date" not in html
    assert "Month to date" not in text


def test_send_raises_when_ses_sender_not_configured(monkeypatch):
    monkeypatch.delenv("SES_SENDER")
    with pytest.raises(ValueError, match="ses_sender"):
        send_usage_digest_email(["ops@example.com"], _data())


def test_send_calls_ses_for_each_recipient(mocker):
    mock_send = mocker.patch(f"{_MODULE}.ses_service.send_email")
    failed = send_usage_digest_email(["a@example.com", "b@example.com"], _data())
    assert failed == []
    assert mock_send.call_count == 2


def test_send_returns_failed_addresses_on_error(mocker):
    mocker.patch(f"{_MODULE}.ses_service.send_email", side_effect=RuntimeError("SES down"))
    failed = send_usage_digest_email(["a@example.com"], _data())
    assert failed == ["a@example.com"]
