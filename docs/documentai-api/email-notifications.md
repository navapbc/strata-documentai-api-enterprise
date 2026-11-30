# Email Notifications

The API can be configured to send email notifications via Amazon SES. Currently one email type is defined - an account-approval notification when a super-admin approves a pending user.

**Emails are best-effort** - a failure never blocks the operation that triggered the email notification.

## How It Works

1. A super-admin calls `POST /v1/admin/users/{username}/approve`
2. The user is placed in the appropriate Cognito group
3. `send_approval_email` looks up the user's email via Cognito, renders the HTML template, and calls SES
4. The API response includes `email_notification_status` - `"sent"`, `"skipped"`, or `"failed"`
5. The admin UI shows a warning toast if the status is `"failed"` (approval still succeeded)

## Email Status Values

| Status | Meaning |
|---|---|
| `"sent"` | SES accepted the message |
| `"skipped"` | SES is disabled (`SES_ENABLED=false`), `SES_SENDER` is not set, or the user has no email address in Cognito |
| `"failed"` | SES returned an error or Cognito lookup failed - logged, never re-raised |

## Infrastructure

SES is configured in Terraform. The sender domain is read from SSM at plan time - no `tfvars` entry needed.

> **Note:** New SES accounts start in the sandbox, where mail is delivered only to verified recipients. Request production access before enabling email for real users. In the sandbox, sends to other addresses fail and the approve endpoint reports `"failed"`.

### Bootstrap (once per environment)

> **Note:** Create this parameter before the first `terraform plan` - the plan reads it and fails if it is missing.

```bash
aws ssm put-parameter \
  --name "/<project_name>/<environment>/ses-sender-domain" \
  --value "yourdomain.com" \
  --type String
```

The Terraform operator IAM principal needs `ssm:GetParameter` on the SSM path. This grant is outside Terraform's scope and must be applied separately. Terraform trims surrounding whitespace from the value, but store the value cleanly without whitespace.

### Email logo

The email header loads `{APP_BASE_URL}/email-logo.png` from the admin UI's CloudFront distribution. `make deploy-admin-ui` uploads the file from `ui/admin/email-logo.png`. If it is missing, CloudFront's SPA fallback serves `index.html` for the image and mail clients show a broken image. The email still reads correctly without the logo.

> **Note:** `email-logo.png` must stay in `deploy-admin-ui`'s `--include` list. The sync uses `--delete`, so a file left off the list is removed from the bucket on the next deploy.

### Environment Variables

See [Email / SES in environment-variables.md](environment-variables.md#email--ses).

### IAM

The API role needs two grants, both managed in Terraform:

- `ses:SendEmail` on the sender domain identity
- `cognito-idp:AdminGetUser` (to look up the approved user's email address)

## Adding a New Email Template

1\. Add a template to `src/documentai_api/templates/email/` (Jinja2 HTML)  
2\. Register the template name in `constants/email.py` under `EmailTemplate`  
3\. Add a sender function in `utils/email.py` following the same pattern as `send_approval_email` - look up the recipient, render the template, call `ses_service.send_email`, return `EmailStatus`  

## Local Development

SES is disabled by default. Locally, the approve user endpoint returns `"skipped"` and no email is sent. No AWS credentials are needed for email notifications.

To test sending locally, add these to your `.env` (loaded by `docker compose`) and use AWS credentials for an account with a verified sender domain:

```bash
SES_ENABLED=true
SES_SENDER=noreply@yourdomain.com
```

In sandbox mode, the recipient address must also be verified. To check the template without sending anything, render it with Jinja2 and open the output in a browser.

## Deliverability and Troubleshooting

- **SES production access:** required for each account that sends to real users (see the note under [Infrastructure](#infrastructure)).
- **DKIM:** enable Easy DKIM on the sending domain. A custom MAIL FROM domain lets SPF align with the From address as well.
- **DMARC:** publish a `_dmarc` TXT record for the sending domain (start with `p=none`). Without a policy, Gmail reports DMARC as failing and is more likely to file new-domain mail as spam.
- **Reputation:** a new sending domain with no history can land in spam at first even when authentication passes.
- **Failures are logged, not raised.** If users report no email, search the API Lambda logs for `Failed to send approval email`. SES errors such as an unverified recipient (sandbox) or an invalid sender (for example, stray whitespace in the domain) appear in that entry's stack trace. SES sending statistics in the console can lag by several minutes, and SES does not keep message content.

## Security

- The sender domain is stored in SSM as a plain `String` (not a secret - it appears in email headers)
- No recipient addresses are stored; they are fetched from Cognito at send time and discarded
- SES IAM permissions are scoped to `ses:SendEmail` on `arn:aws:ses:<region>:<account>:identity/<domain>` only
- Recipient addresses are not written to logs
