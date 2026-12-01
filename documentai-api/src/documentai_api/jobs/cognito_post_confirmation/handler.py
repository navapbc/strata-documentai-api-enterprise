"""Lambda handler for the Cognito post-confirmation trigger."""

from typing import Any

from documentai_api.jobs.cognito_post_confirmation.main import main
from documentai_api.logging import get_logger, init

logger = get_logger(__name__)


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Cognito post-confirmation trigger.

    Sends a confirmation email to the new user and notifies configured admins.
    Never raises - a failure must not break the user's confirmation flow.
    Only acts on PostConfirmation_ConfirmSignUp; ignores other trigger sources
    such as PostConfirmation_ConfirmForgotPassword.
    """
    if event.get("triggerSource") != "PostConfirmation_ConfirmSignUp":
        return event

    try:
        with init(__package__):
            main(event)
    except Exception:
        logger.exception("Unhandled error in post-confirmation handler")

    return event
