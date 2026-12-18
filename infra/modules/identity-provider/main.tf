# --- Cognito User Pool ---

resource "aws_cognito_user_pool" "this" {
  name = var.name

  deletion_protection = var.is_temporary ? "INACTIVE" : "ACTIVE"

  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]

  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }

  device_configuration {
    challenge_required_on_new_device      = true
    device_only_remembered_on_user_prompt = true
  }

  email_configuration {
    source_arn             = var.domain_identity_arn
    email_sending_account  = var.domain_identity_arn != null ? "DEVELOPER" : "COGNITO_DEFAULT"
    from_email_address     = var.domain_identity_arn != null ? (var.sender_display_name != null ? "${var.sender_display_name} <${var.sender_email}>" : var.sender_email) : null
    reply_to_email_address = var.reply_to_email
  }

  password_policy {
    minimum_length                   = var.password_minimum_length
    temporary_password_validity_days = var.temporary_password_validity_days
  }

  # MFA: set to "ON" in production to enforce TOTP for all users
  mfa_configuration = "OPTIONAL"
  software_token_mfa_configuration {
    enabled = true
  }

  user_pool_add_ons {
    advanced_security_mode = "AUDIT"
  }

  username_configuration {
    case_sensitive = false
  }

  user_attribute_update_settings {
    attributes_require_verification_before_update = ["email"]
  }

  schema {
    name                = "email"
    attribute_data_type = "String"
    mutable             = true
    required            = true

    string_attribute_constraints {
      max_length = 2048
      min_length = 0
    }
  }

  # Custom attribute: tenant the user belongs to (set by super-admin on approval).
  # Mutable so super-admins can re-assign users to a different tenant.
  schema {
    name                = "tenant_id"
    attribute_data_type = "String"
    mutable             = true
    required            = false

    string_attribute_constraints {
      max_length = 128
      min_length = 1
    }
  }

  verification_message_template {
    default_email_option = "CONFIRM_WITH_CODE"
    email_message        = var.verification_email_message
    email_subject        = var.verification_email_subject
  }

  dynamic "lambda_config" {
    for_each = local.any_lambda_trigger ? [1] : []
    content {
      pre_sign_up                    = local.domain_restriction_enabled ? aws_lambda_function.pre_signup[0].arn : null
      post_confirmation              = var.post_confirmation_lambda_arn
      define_auth_challenge          = local.otp_enabled ? aws_lambda_function.otp_define[0].arn : null
      create_auth_challenge          = local.otp_enabled ? aws_lambda_function.otp_create[0].arn : null
      verify_auth_challenge_response = local.otp_enabled ? aws_lambda_function.otp_verify[0].arn : null
    }
  }
}

# --- App Client ---

# --- Google OAuth credentials (resolved from SSM or direct variable) ---

data "aws_ssm_parameter" "google_client_id" {
  count = var.google_client_id_ssm_param != null ? 1 : 0
  name  = var.google_client_id_ssm_param
}

data "aws_ssm_parameter" "google_client_secret" {
  count = var.google_client_secret_ssm_param != null ? 1 : 0
  name  = var.google_client_secret_ssm_param
}

locals {
  resolved_google_client_id = try(coalesce(
    var.google_client_id,
    try(data.aws_ssm_parameter.google_client_id[0].value, null),
  ), null)
  resolved_google_client_secret = try(coalesce(
    var.google_client_secret,
    try(data.aws_ssm_parameter.google_client_secret[0].value, null),
  ), null)
  google_enabled = local.resolved_google_client_id != null
}

resource "aws_cognito_user_pool_client" "this" {
  name         = "${var.name}-client"
  user_pool_id = aws_cognito_user_pool.this.id

  callback_urls                = var.callback_urls
  logout_urls                  = var.logout_urls
  supported_identity_providers = local.google_enabled ? ["COGNITO", "Google"] : ["COGNITO"]

  refresh_token_validity = 1
  access_token_validity  = 60
  id_token_validity      = 60

  token_validity_units {
    refresh_token = "days"
    access_token  = "minutes"
    id_token      = "minutes"
  }

  generate_secret                      = false
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["phone", "email", "openid", "profile"]
  explicit_auth_flows                  = ["ALLOW_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH", "ALLOW_CUSTOM_AUTH"]

  prevent_user_existence_errors = "ENABLED"

  enable_token_revocation                       = true
  enable_propagate_additional_user_context_data = false

  read_attributes = ["email", "email_verified", "phone_number", "phone_number_verified", "updated_at", "custom:tenant_id"]
  # tenant_id is intentionally NOT in write_attributes - users must not set their
  # own tenant. It's written via AdminUpdateUserAttributes from the backend.
  write_attributes = ["email", "updated_at", "phone_number"]

  depends_on = [aws_cognito_identity_provider.google]
}

# --- Google Identity Provider (conditional) ---

resource "aws_cognito_user_pool_domain" "this" {
  count        = local.google_enabled ? 1 : 0
  domain       = "${var.name}-auth"
  user_pool_id = aws_cognito_user_pool.this.id
}

resource "aws_cognito_identity_provider" "google" {
  count         = local.google_enabled ? 1 : 0
  user_pool_id  = aws_cognito_user_pool.this.id
  provider_name = "Google"
  provider_type = "Google"

  provider_details = {
    client_id                     = local.resolved_google_client_id
    client_secret                 = local.resolved_google_client_secret
    authorize_scopes              = "openid email profile"
    attributes_url                = "https://people.googleapis.com/v1/people/me?personFields="
    attributes_url_add_attributes = "true"
    authorize_url                 = "https://accounts.google.com/o/oauth2/v2/auth"
    oidc_issuer                   = "https://accounts.google.com"
    token_request_method          = "POST"
    token_url                     = "https://www.googleapis.com/oauth2/v4/token"
  }

  attribute_mapping = {
    email    = "email"
    username = "sub"
  }
}

# --- Cognito Groups (roles) ---

resource "aws_cognito_user_group" "super_admin" {
  name         = "super-admin"
  user_pool_id = aws_cognito_user_pool.this.id
  description  = "Full cross-tenant access. Can approve users and manage roles."
  precedence   = 1
}

resource "aws_cognito_user_group" "tenant_admin" {
  name         = "tenant-admin"
  user_pool_id = aws_cognito_user_pool.this.id
  description  = "Scoped to a single tenant. Can manage API keys for that tenant."
  precedence   = 10
}

# --- Pre Sign-Up Lambda (email domain restriction for federated users) ---

locals {
  domain_restriction_enabled = local.google_enabled && length(var.google_allowed_domains) > 0
  otp_enabled                = var.otp_enabled
  any_lambda_trigger         = local.domain_restriction_enabled || var.post_confirmation_enabled || local.otp_enabled
}

data "archive_file" "pre_signup" {
  count       = local.domain_restriction_enabled ? 1 : 0
  type        = "zip"
  output_path = "${path.module}/.build/pre_signup.zip"

  source {
    content  = <<-PYTHON
import os, json

ALLOWED_DOMAINS = json.loads(os.environ.get("ALLOWED_DOMAINS", "[]"))

def handler(event, context):
    email = event["request"]["userAttributes"].get("email", "").lower()
    if ALLOWED_DOMAINS:
        domain = email.split("@")[-1] if "@" in email else ""
        if domain not in ALLOWED_DOMAINS:
            raise Exception(f"Email domain '{domain}' is not allowed.")
    return event
PYTHON
    filename = "index.py"
  }
}

resource "aws_lambda_function" "pre_signup" {
  count         = local.domain_restriction_enabled ? 1 : 0
  function_name = "${var.name}-pre-signup"
  description   = "Cognito pre-signup trigger: blocks federated sign-ups from non-allowlisted email domains"
  role          = aws_iam_role.pre_signup[0].arn
  handler       = "index.handler"
  runtime       = "python3.11"
  timeout       = 5
  filename      = data.archive_file.pre_signup[0].output_path

  source_code_hash = data.archive_file.pre_signup[0].output_base64sha256

  environment {
    variables = {
      ALLOWED_DOMAINS = jsonencode([for d in var.google_allowed_domains : lower(d)])
    }
  }
}

resource "aws_iam_role" "pre_signup" {
  count = local.domain_restriction_enabled ? 1 : 0
  name  = "${var.name}-pre-signup"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action    = "sts:AssumeRole"
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "pre_signup_logs" {
  count      = local.domain_restriction_enabled ? 1 : 0
  role       = aws_iam_role.pre_signup[0].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_cloudwatch_log_group" "pre_signup" {
  count             = local.domain_restriction_enabled ? 1 : 0
  name              = "/aws/lambda/${var.name}-pre-signup"
  retention_in_days = 30
}

resource "aws_lambda_permission" "pre_signup" {
  count         = local.domain_restriction_enabled ? 1 : 0
  statement_id  = "AllowCognitoInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.pre_signup[0].function_name
  principal     = "cognito-idp.amazonaws.com"
  source_arn    = aws_cognito_user_pool.this.arn
}

# --- OTP Email Sign-In (Custom Auth Challenge) ---

data "archive_file" "otp_define" {
  count       = local.otp_enabled ? 1 : 0
  type        = "zip"
  output_path = "${path.module}/.build/otp_define.zip"

  source {
    content  = <<-PYTHON
def handler(event, context):
    session = event["request"]["session"]
    if len(session) == 0:
        event["response"]["challengeName"] = "CUSTOM_CHALLENGE"
        event["response"]["issueTokens"] = False
        event["response"]["failAuthentication"] = False
    elif len(session) >= 3 and session[-1]["challengeResult"] is False:
        event["response"]["issueTokens"] = False
        event["response"]["failAuthentication"] = True
    elif session[-1]["challengeName"] == "CUSTOM_CHALLENGE" and session[-1]["challengeResult"] is True:
        event["response"]["issueTokens"] = True
        event["response"]["failAuthentication"] = False
    else:
        event["response"]["challengeName"] = "CUSTOM_CHALLENGE"
        event["response"]["issueTokens"] = False
        event["response"]["failAuthentication"] = False
    return event
PYTHON
    filename = "index.py"
  }
}

data "archive_file" "otp_create" {
  count       = local.otp_enabled ? 1 : 0
  type        = "zip"
  output_path = "${path.module}/.build/otp_create.zip"

  source {
    content  = <<-PYTHON
import os, secrets, string, boto3

SES_SENDER = os.environ["SES_SENDER"]
SES_REGION = os.environ.get("SES_REGION", "us-east-1")
CODE_PREFIX = "CODE-"
SIMULATOR_ADDRESS = "success@simulator.amazonses.com"

def respond(event, email, otp):
    event["response"]["publicChallengeParameters"] = {"email": email}
    event["response"]["privateChallengeParameters"] = {"otp": otp}
    event["response"]["challengeMetadata"] = CODE_PREFIX + otp
    return event

def handler(event, context):
    if event["request"].get("challengeName") != "CUSTOM_CHALLENGE":
        return event

    email = (event["request"].get("userAttributes") or {}).get("email", "")
    known_user = bool(email) and not event["request"].get("userNotFound")
    session = event["request"].get("session") or []
    previous = session[-1].get("challengeMetadata", "") if session else ""

    if previous.startswith(CODE_PREFIX):
        # Retry after a wrong answer: reuse the code already emailed, send nothing.
        otp = previous[len(CODE_PREFIX):]
    else:
        otp = "".join(secrets.choice(string.digits) for _ in range(6))
        # Unknown user: make the same SES call, addressed to the SES mailbox
        # simulator, so response time does not reveal whether the account exists.
        # Nothing is delivered and the code is never usable.
        recipient = email if known_user else SIMULATOR_ADDRESS
        try:
            ses = boto3.client("ses", region_name=SES_REGION)
            ses.send_email(
                Source=SES_SENDER,
                Destination={"ToAddresses": [recipient]},
                Message={
                    "Subject": {"Data": "Your sign-in code"},
                    "Body": {"Text": {"Data": f"Your one-time sign-in code is: {otp}\n\nThis code expires in 3 minutes."}},
                },
            )
        except Exception:
            if known_user:
                raise

    return respond(event, email if known_user else "", otp)
PYTHON
    filename = "index.py"
  }
}

data "archive_file" "otp_verify" {
  count       = local.otp_enabled ? 1 : 0
  type        = "zip"
  output_path = "${path.module}/.build/otp_verify.zip"

  source {
    content  = <<-PYTHON
import hmac

def handler(event, context):
    expected = event["request"]["privateChallengeParameters"]["otp"]
    provided = event["request"]["challengeAnswer"]
    event["response"]["answerCorrect"] = hmac.compare_digest(
        str(provided).encode(), expected.encode()
    )
    return event
PYTHON
    filename = "index.py"
  }
}

resource "aws_iam_role" "otp" {
  count = local.otp_enabled ? 1 : 0
  name  = "${var.name}-otp"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action    = "sts:AssumeRole"
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "otp_logs" {
  count      = local.otp_enabled ? 1 : 0
  role       = aws_iam_role.otp[0].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "otp_ses" {
  count = local.otp_enabled ? 1 : 0
  name  = "ses-send"
  role  = aws_iam_role.otp[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = "ses:SendEmail"
      # Prefer otp_ses_identity_arn, then domain_identity_arn, then "*".
      # Keeping this separate from domain_identity_arn avoids switching
      # Cognito's email_sending_account to DEVELOPER unintentionally.
      Resource = coalesce(var.otp_ses_identity_arn, var.domain_identity_arn, "*")
    }]
  })
}

resource "aws_lambda_function" "otp_define" {
  count            = local.otp_enabled ? 1 : 0
  function_name    = "${var.name}-otp-define"
  description      = "Cognito custom auth: define OTP challenge"
  role             = aws_iam_role.otp[0].arn
  handler          = "index.handler"
  runtime          = "python3.11"
  timeout          = 5
  filename         = data.archive_file.otp_define[0].output_path
  source_code_hash = data.archive_file.otp_define[0].output_base64sha256
}

resource "aws_lambda_function" "otp_create" {
  count            = local.otp_enabled ? 1 : 0
  function_name    = "${var.name}-otp-create"
  description      = "Cognito custom auth: create and email OTP"
  role             = aws_iam_role.otp[0].arn
  handler          = "index.handler"
  runtime          = "python3.11"
  timeout          = 10
  filename         = data.archive_file.otp_create[0].output_path
  source_code_hash = data.archive_file.otp_create[0].output_base64sha256

  environment {
    variables = {
      SES_SENDER = var.otp_ses_sender
      SES_REGION = var.otp_ses_region
    }
  }
}

resource "aws_lambda_function" "otp_verify" {
  count            = local.otp_enabled ? 1 : 0
  function_name    = "${var.name}-otp-verify"
  description      = "Cognito custom auth: verify OTP answer"
  role             = aws_iam_role.otp[0].arn
  handler          = "index.handler"
  runtime          = "python3.11"
  timeout          = 5
  filename         = data.archive_file.otp_verify[0].output_path
  source_code_hash = data.archive_file.otp_verify[0].output_base64sha256
}

resource "aws_cloudwatch_log_group" "otp_define" {
  count             = local.otp_enabled ? 1 : 0
  name              = "/aws/lambda/${var.name}-otp-define"
  retention_in_days = 30
}

resource "aws_cloudwatch_log_group" "otp_create" {
  count             = local.otp_enabled ? 1 : 0
  name              = "/aws/lambda/${var.name}-otp-create"
  retention_in_days = 30
}

resource "aws_cloudwatch_log_group" "otp_verify" {
  count             = local.otp_enabled ? 1 : 0
  name              = "/aws/lambda/${var.name}-otp-verify"
  retention_in_days = 30
}

resource "aws_lambda_permission" "otp_define" {
  count         = local.otp_enabled ? 1 : 0
  statement_id  = "AllowCognitoInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.otp_define[0].function_name
  principal     = "cognito-idp.amazonaws.com"
  source_arn    = aws_cognito_user_pool.this.arn
}

resource "aws_lambda_permission" "otp_create" {
  count         = local.otp_enabled ? 1 : 0
  statement_id  = "AllowCognitoInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.otp_create[0].function_name
  principal     = "cognito-idp.amazonaws.com"
  source_arn    = aws_cognito_user_pool.this.arn
}

resource "aws_lambda_permission" "otp_verify" {
  count         = local.otp_enabled ? 1 : 0
  statement_id  = "AllowCognitoInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.otp_verify[0].function_name
  principal     = "cognito-idp.amazonaws.com"
  source_arn    = aws_cognito_user_pool.this.arn
}

# --- Post-Confirmation Lambda permission ---

resource "aws_lambda_permission" "post_confirmation" {
  count         = var.post_confirmation_enabled ? 1 : 0
  statement_id  = "AllowCognitoInvoke"
  action        = "lambda:InvokeFunction"
  function_name = var.post_confirmation_lambda_name
  principal     = "cognito-idp.amazonaws.com"
  source_arn    = aws_cognito_user_pool.this.arn
}
