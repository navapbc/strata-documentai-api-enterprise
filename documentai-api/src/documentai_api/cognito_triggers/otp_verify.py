"""Cognito VerifyAuthChallengeResponse trigger for emailed one-time-code sign-in."""

import hmac
from typing import Any


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Mark the answer correct only if it matches the emailed code."""
    expected = event["request"]["privateChallengeParameters"]["otp"]
    provided = str(event["request"].get("challengeAnswer") or "")
    # Compare as bytes: hmac.compare_digest raises TypeError on non-ASCII str.
    event["response"]["answerCorrect"] = hmac.compare_digest(provided.encode(), expected.encode())
    return event
