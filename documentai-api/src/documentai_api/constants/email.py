from enum import StrEnum

SENDER_DISPLAY_NAME = "DocumentAI"


class DigestFrequency(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


class EmailTemplate:
    USER_APPROVAL = "approval.html"
    ACCESS_REQUEST_CONFIRMATION = "access_request.html"
    ACCESS_REQUEST_ADMIN_NOTIFICATION = "access_request_admin.html"
    NOTIFICATION_RECIPIENT_ADDED = "notification_recipient_added.html"
    NOTIFICATION_RECIPIENT_REMOVED = "notification_recipient_removed.html"
    TEST_NOTIFICATION = "test_notification.html"
    USAGE_DIGEST = "usage_digest.html"


class UsageDigestDefaults:
    """Send time for the daily usage digest, used until an admin saves one in Settings."""

    # Stored as JSON {"hour": int, "timezone": str} at {SSM_PREFIX}/{SCHEDULE_SSM_SUFFIX}
    SCHEDULE_SSM_SUFFIX = "usage-digest/schedule"
    HOUR = 8
    TIMEZONE = "America/New_York"
    # Tenant rows listed in the digest; the rest are summarized as "Plus N additional tenants."
    TOP_TENANTS = 5


class DigestStatus(StrEnum):
    """Outcome of one usage-digest run, reported as digest_status in the Lambda result."""

    SENT = "sent"
    SKIPPED_NOT_CONFIGURED = "skipped_not_configured"
    SKIPPED_NONE_DUE = "skipped_none_due"
    SKIPPED_NOT_DUE = "skipped_not_due"
    SKIPPED_ALREADY_SENT = "skipped_already_sent"
    SKIPPED_REPORT_PENDING = "skipped_report_pending"
    FAILED = "failed"
