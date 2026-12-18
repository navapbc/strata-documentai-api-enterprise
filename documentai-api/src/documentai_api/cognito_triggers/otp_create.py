"""Cognito CreateAuthChallenge trigger for emailed one-time-code sign-in."""

import os
import secrets
import string
from functools import cache
from typing import Any

import boto3

CHALLENGE_NAME = "CUSTOM_CHALLENGE"
CODE_LENGTH = 6

# Marks the code carried between attempts in the session's challengeMetadata.
CODE_PREFIX = "CODE-"

# SES mailbox simulator. Sending here delivers nothing, so unknown users get the same SES call
# (and response time) as real ones.
SIMULATOR_ADDRESS = "success@simulator.amazonses.com"

DEFAULT_SES_REGION = "us-east-1"


# Deliberately not AWSClientFactory.get_ses_client(): that module imports documentai_api.logging
# and config (pydantic), which are not in this function's zip (see this package's __init__ for
# why) and would add start-up time against Cognito's 5-second trigger limit. It also reads
# AWS_REGION, while SES may live in a different region (SES_REGION).
@cache
def _ses_client() -> Any:
    return boto3.client("ses", region_name=os.environ.get("SES_REGION", DEFAULT_SES_REGION))


# Build the SES client while the Lambda is initializing, where it gets full CPU and the time
# does not count against Cognito's 5-second trigger limit. A cold first sign-in otherwise
# spends that time loading boto3's service model on a throttled CPU.
if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
    _ses_client()


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Create the one-time code and email it.

    A retry after a wrong answer reuses the code already sent and emails nothing. An unknown
    user gets an indistinguishable challenge with a code that is never delivered, so the caller
    cannot tell whether the account exists.
    """
    request = event["request"]
    if request.get("challengeName") != CHALLENGE_NAME:
        return event

    email = (request.get("userAttributes") or {}).get("email", "")
    known_user = bool(email) and not request.get("userNotFound")
    session = request.get("session") or []
    previous = session[-1].get("challengeMetadata", "") if session else ""

    if previous.startswith(CODE_PREFIX):
        code = previous[len(CODE_PREFIX) :]
    else:
        code = _new_code()
        _send_code(email if known_user else SIMULATOR_ADDRESS, code, raise_on_error=known_user)

    return _respond(event, email if known_user else "", code)


def _new_code() -> str:
    return "".join(secrets.choice(string.digits) for _ in range(CODE_LENGTH))


def _send_code(recipient: str, code: str, *, raise_on_error: bool) -> None:
    """Email the code. Errors for the simulator are swallowed so they cannot reveal an unknown user."""
    try:
        _ses_client().send_email(
            Source=os.environ["SES_SENDER"],
            Destination={"ToAddresses": [recipient]},
            Message={
                "Subject": {"Data": "Your sign-in code"},
                "Body": {
                    "Text": {
                        "Data": (
                            f"Your one-time sign-in code is: {code}\n\n"
                            "This code expires in 3 minutes."
                        )
                    }
                },
            },
        )
    except Exception:
        if raise_on_error:
            raise


def _respond(event: dict[str, Any], email: str, code: str) -> dict[str, Any]:
    response = event["response"]
    response["publicChallengeParameters"] = {"email": email}
    response["privateChallengeParameters"] = {"otp": code}
    response["challengeMetadata"] = CODE_PREFIX + code
    return event
