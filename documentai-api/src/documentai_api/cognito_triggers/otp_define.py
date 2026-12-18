"""Cognito DefineAuthChallenge trigger for emailed one-time-code sign-in."""

from typing import Any

CHALLENGE_NAME = "CUSTOM_CHALLENGE"

# Wrong answers allowed in one sign-in session before Cognito fails it. The login page
# mirrors this number (OTP_MAX_ATTEMPTS in ui/shared/views/login/login.js).
MAX_ATTEMPTS = 3


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Decide the next step of the custom auth flow.

    Issue the code challenge first, reissue it after a wrong answer, fail the session after
    `MAX_ATTEMPTS` wrong answers, and issue tokens after a correct one.
    """
    session = event["request"]["session"]
    response = event["response"]

    if not session:
        _ask_for_code(response)
    elif len(session) >= MAX_ATTEMPTS and session[-1]["challengeResult"] is False:
        response["issueTokens"] = False
        response["failAuthentication"] = True
    elif session[-1]["challengeName"] == CHALLENGE_NAME and session[-1]["challengeResult"] is True:
        response["issueTokens"] = True
        response["failAuthentication"] = False
    else:
        _ask_for_code(response)

    return event


def _ask_for_code(response: dict[str, Any]) -> None:
    response["challengeName"] = CHALLENGE_NAME
    response["issueTokens"] = False
    response["failAuthentication"] = False
