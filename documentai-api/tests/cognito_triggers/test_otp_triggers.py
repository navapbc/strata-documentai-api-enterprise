"""Tests for the emailed one-time-code Cognito triggers."""

from typing import Any

import pytest

from documentai_api.cognito_triggers import otp_create, otp_define, otp_verify

USER_EMAIL = "user@example.com"
SES_SENDER = "noreply@example.com"
EMAILED_CODE = "123456"
WRONG_CODE = "000000"
FULLWIDTH_CODE = "".join(chr(ord(digit) + 0xFEE0) for digit in EMAILED_CODE)


@pytest.fixture(autouse=True)
def ses_env(monkeypatch):
    monkeypatch.setenv("SES_SENDER", SES_SENDER)


@pytest.fixture
def ses(mocker):
    return mocker.patch.object(otp_create, "_ses_client").return_value


def _answered(*results: bool) -> list[dict[str, object]]:
    return [
        {"challengeName": otp_define.CHALLENGE_NAME, "challengeResult": result}
        for result in results
    ]


def _define_event(session: list[dict[str, object]]) -> dict[str, object]:
    return {"request": {"session": session}, "response": {}}


def _create_event(
    *,
    attributes: dict[str, str] | None = None,
    session: list[dict[str, object]] | None = None,
    user_not_found: bool = False,
    challenge_name: str = otp_create.CHALLENGE_NAME,
) -> dict[str, object]:
    request: dict[str, object] = {
        "challengeName": challenge_name,
        "userAttributes": {"email": USER_EMAIL} if attributes is None else attributes,
        "session": session or [],
    }
    if user_not_found:
        request["userNotFound"] = True
    return {"request": request, "response": {}}


def _verify_event(answer: object, expected: str = EMAILED_CODE) -> dict[str, object]:
    return {
        "request": {
            "privateChallengeParameters": {"otp": expected},
            "challengeAnswer": answer,
        },
        "response": {},
    }


def _sent_to(ses: Any) -> list[str]:
    return [call.kwargs["Destination"]["ToAddresses"][0] for call in ses.send_email.call_args_list]


##############################################################################
# DefineAuthChallenge
##############################################################################


def test_define_asks_for_a_code_at_the_start():
    response = otp_define.handler(_define_event([]), None)["response"]

    assert response["challengeName"] == otp_define.CHALLENGE_NAME
    assert response["issueTokens"] is False
    assert response["failAuthentication"] is False


@pytest.mark.parametrize("wrong_answers", range(1, otp_define.MAX_ATTEMPTS))
def test_define_asks_again_after_a_wrong_answer_below_the_limit(wrong_answers):
    session = _answered(*([False] * wrong_answers))

    response = otp_define.handler(_define_event(session), None)["response"]

    assert response["challengeName"] == otp_define.CHALLENGE_NAME
    assert response["failAuthentication"] is False


def test_define_fails_the_session_at_the_attempt_limit():
    session = _answered(*([False] * otp_define.MAX_ATTEMPTS))

    response = otp_define.handler(_define_event(session), None)["response"]

    assert response["failAuthentication"] is True
    assert response["issueTokens"] is False


def test_define_issues_tokens_after_a_correct_answer():
    session = _answered(False, True)

    response = otp_define.handler(_define_event(session), None)["response"]

    assert response["issueTokens"] is True
    assert response["failAuthentication"] is False


##############################################################################
# CreateAuthChallenge
##############################################################################


def test_create_ignores_other_challenge_types(ses):
    event = _create_event(challenge_name="SRP_A")

    assert otp_create.handler(event, None) is event
    ses.send_email.assert_not_called()


def test_create_emails_a_six_digit_code_to_a_known_user(ses):
    response = otp_create.handler(_create_event(), None)["response"]

    code = response["privateChallengeParameters"]["otp"]
    assert len(code) == otp_create.CODE_LENGTH
    assert code.isdigit()
    assert _sent_to(ses) == [USER_EMAIL]
    assert ses.send_email.call_args.kwargs["Source"] == SES_SENDER
    assert code in ses.send_email.call_args.kwargs["Message"]["Body"]["Text"]["Data"]
    assert response["publicChallengeParameters"] == {"email": USER_EMAIL}


def test_create_carries_the_code_in_challenge_metadata(ses):
    response = otp_create.handler(_create_event(), None)["response"]

    code = response["privateChallengeParameters"]["otp"]
    assert response["challengeMetadata"] == otp_create.CODE_PREFIX + code


def test_create_reuses_the_code_and_sends_nothing_on_retry(ses):
    session: list[dict[str, object]] = [
        {"challengeMetadata": otp_create.CODE_PREFIX + EMAILED_CODE}
    ]

    response = otp_create.handler(_create_event(session=session), None)["response"]

    assert response["privateChallengeParameters"] == {"otp": EMAILED_CODE}
    ses.send_email.assert_not_called()


def test_create_raises_when_sending_to_a_known_user_fails(ses):
    ses.send_email.side_effect = RuntimeError("ses down")

    with pytest.raises(RuntimeError):
        otp_create.handler(_create_event(), None)


@pytest.mark.parametrize(
    "event",
    [
        _create_event(attributes={}),
        _create_event(user_not_found=True),
    ],
    ids=["no email attribute", "userNotFound flag"],
)
def test_create_sends_unknown_users_to_the_simulator_with_no_email(ses, event):
    response = otp_create.handler(event, None)["response"]

    assert _sent_to(ses) == [otp_create.SIMULATOR_ADDRESS]
    assert response["publicChallengeParameters"] == {"email": ""}
    assert response["privateChallengeParameters"]["otp"]


def test_create_swallows_send_errors_for_unknown_users(ses):
    ses.send_email.side_effect = RuntimeError("ses down")

    response = otp_create.handler(_create_event(attributes={}), None)["response"]

    assert response["publicChallengeParameters"] == {"email": ""}


def test_create_sends_nothing_on_retry_for_unknown_users(ses):
    session: list[dict[str, object]] = [
        {"challengeMetadata": otp_create.CODE_PREFIX + EMAILED_CODE}
    ]

    otp_create.handler(_create_event(attributes={}, session=session), None)

    ses.send_email.assert_not_called()


def test_ses_client_uses_the_configured_region_and_is_built_once(mocker, monkeypatch):
    monkeypatch.setenv("SES_REGION", "us-west-2")
    otp_create._ses_client.cache_clear()
    build = mocker.patch("documentai_api.cognito_triggers.otp_create.boto3.client")

    otp_create._ses_client()
    otp_create._ses_client()

    build.assert_called_once_with("ses", region_name="us-west-2")
    otp_create._ses_client.cache_clear()


##############################################################################
# VerifyAuthChallengeResponse
##############################################################################


def test_verify_accepts_the_emailed_code():
    assert otp_verify.handler(_verify_event(EMAILED_CODE), None)["response"]["answerCorrect"]


@pytest.mark.parametrize("answer", [WRONG_CODE, "", None, FULLWIDTH_CODE, "ünï€"])
def test_verify_rejects_anything_else(answer):
    assert otp_verify.handler(_verify_event(answer), None)["response"]["answerCorrect"] is False
