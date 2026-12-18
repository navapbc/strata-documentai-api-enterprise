# Authorization

The platform supports two ways to authenticate: interactive sign-in for users accessing the admin console, and API keys for programmatic clients submitting documents.

## User sign-in (admin console)

Admin console users sign in with email and password through AWS Cognito, followed by a one-time code from an authenticator app (TOTP MFA). Successful sign-in produces a short-lived token that the browser includes with every request. The token carries the user's role and tenant assignment - the API uses these to determine what the user is allowed to see and do.

Two alternatives are optionally available. The platform receives the same Cognito token either way - the API backend requires no changes to support them.

- **Google SSO.** Users sign in with a Google account instead of email and password. See [Google SSO](google-sso.md).
- **Email code (OTP).** Users enter their email address and receive a six-digit one-time code instead of typing a password. See below.

Google and password sign-in appear as two tabs on the login page. A person who signs in both ways ends up with two Cognito users that share an email address. The platform does not link or merge them, so a super-admin assigns roles to each user separately.

### Email code sign-in (OTP)

Email code sign-in is a convenience alternative to a password, not a second factor. It is off by default.

**How it works.** The user selects "Send me a one-time code" on the Password tab and enters the email address on their account. Cognito custom authentication calls three Lambda functions: one decides the challenge, one creates a six-digit code and emails it through SES, and one checks the answer. The user has three attempts within the session, which lasts about three minutes. A wrong answer reuses the same code, so no second email is sent. After the third wrong answer the session fails and the user starts over.

**What it does not do**
- **It skips TOTP MFA.** Cognito does not apply the pool's MFA to custom authentication, so a user with an authenticator app enrolled can still sign in with only an email code. Anyone who can read the user's inbox can sign in. Treat the mailbox as the credential.
- **It does not work for Google-only accounts.** Those users have no native Cognito user to send a code to. The request screen tells Google users to use the Google tab.
- **It has no extra rate limiting.** Only Cognito's built-in throttling applies. A per-address limit on code requests is not implemented.
- **It does not reveal whether an account exists.** The "Check your email" screen says "If an account exists for <the email entered>, we sent a sign-in code" whether or not the account exists.

**Enabling it.** Set `otp_enabled = true` for the environment, then deploy in this order:

1. `make deploy-api` applies the infrastructure and regenerates `config.json` with `cognito_otp_enabled: true`.
2. `make deploy-ui` publishes that `config.json` to the admin and demo UIs.

The button stays hidden until `cognito_otp_enabled` is true in `config.json`, so a stale config never shows an option the user pool cannot serve. The OTP Lambdas send from the same SES sender domain as other platform email, and their permission is limited to that identity. While the SES account is in sandbox mode, codes are delivered only to verified addresses.

## API keys (programmatic clients)

Integrations, batch jobs, and other services authenticate using an API key passed as a header on each request. Keys are scoped to a single tenant - a key can only submit and retrieve documents for the tenant it was created under.

Keys are named so you can identify which system is using which key. They can be revoked immediately from the admin console, and optionally set to expire on a specific date. The plaintext key is shown once at creation and never stored - only a hash is kept. If a key is lost, it must be revoked and a new one generated.

## What happens without a valid credential

Requests without a valid token or API key are rejected with a 401. Users who have signed up but haven't been assigned a role by a super-admin can authenticate but cannot access any functionality - they see a pending approval screen until their account is configured.

For more on roles and tenant assignment, see [Multi-tenancy and access control](access-control.md).
