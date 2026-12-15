# Email Notifications

The API can be configured to send email notifications via Amazon SES: an account-approval notification and recipient-list change notices sent by the API, two access-request emails sent by the Cognito post-confirmation Lambda, and a daily usage digest sent by the usage-report Lambda.

**Emails are best-effort** - a failure never blocks the operation that triggered the email notification.

## Email Types

### Account Approval

Sent when a super-admin approves a pending user via `POST /v1/admin/users/{username}/approve`. See [How Approval Emails Work](#how-approval-emails-work) below.

### Access Request

Triggered automatically by Cognito after a new user completes sign-up (`PostConfirmation_ConfirmSignUp` trigger). Two emails are sent:

1. **Confirmation to the user** - rendered from `access_request.html`, tells them their request was received and is pending review.
2. **Admin notification** - rendered from `access_request_admin.html`, sent once per recipient with **User signup** turned on in the `email_notification_recipients` DynamoDB table. Tells admins a new user is waiting for approval.

Both are handled by the `cognito_post_confirmation` Lambda job. A failure sending either email is logged and swallowed - the user's Cognito confirmation is never rolled back.

### Recipient Added / Removed

Recipients live in the `email_notification_recipients` DynamoDB table and are managed from the Settings page (`/v1/admin/settings/notification-recipients`). Each recipient has an email address and two independent preferences, **User signup** (access-request notifications) and **Daily digest** (usage digest). The API emails the affected address when:

- **Added** (`POST`) - rendered from `notification_recipient_added.html`, tells the person they were added and may receive access-request notifications and the daily usage digest, depending on their preferences. New recipients default to both turned on.
- **Removed** (`DELETE`) - rendered from `notification_recipient_removed.html`, tells the person they will no longer receive them.

Changing a recipient's preferences (`PUT`) sends no notice. Addresses are stored lowercased and must be unique (a duplicate add returns `409`). Notices are sent only after the change is saved and are best-effort like every other email. Changes made directly in DynamoDB (not through the API) send no notice.

The Settings page can also send a test email to one recipient (`POST /v1/admin/settings/notification-recipients/{id}/test`), after a confirmation step in the UI.

### Daily Usage Digest

The `usage-report` Lambda runs daily at 06:00 UTC and, after writing the usage reports to S3, emails a digest for the previous UTC day to every recipient with **Daily digest** turned on in the `email_notification_recipients` table (managed on the Settings page). The email is rendered from `usage_digest.html` and shows:

- Yesterday's documents, pages and estimated cost
- Month-to-date documents and estimated cost
- The top five tenants for yesterday

Sending rules:

- **Only on activity.** If yesterday had no documents, no email is sent.
- **Once per day.** An S3 marker (`usage-report/utc/date=<YYYY-MM-DD>/digest-sent`) is written with a conditional put before sending. Later runs for the same date, such as the `previous-month` rule that also fires on days 1-5, a Lambda retry or a manual invoke, skip with `skipped_already_sent`. If nothing could be delivered the marker is removed so a rerun can retry. After a partial delivery it is kept, to avoid duplicates.
- **Per-recipient.** One recipient failing does not stop the others.

The Lambda's result reports `digest_status`: `sent`, `skipped_no_activity`, `skipped_already_sent`, `skipped_not_configured` (SES disabled or no recipients), or `failed`. A digest problem never fails the report job.

To run the report and digest by hand, see [Generating Usage Reports](../../documentai-api/README.md#generating-usage-reports).

## How Approval Emails Work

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

#### SES Sender

> **Note:** Create the sender-domain parameter before the first `terraform plan` - the plan reads it and fails if it is missing.

```bash
aws ssm put-parameter \
  --name "/<project_name>/<environment>/ses-sender-domain" \
  --value "yourdomain.com" \
  --type String
```

The Terraform operator IAM principal needs `ssm:GetParameter` on the SSM path. This grant is outside Terraform's scope and must be applied separately. Terraform trims surrounding whitespace from the value, but store the value cleanly without whitespace.

#### Configure notification recipients

**Add at least one recipient with User signup turned on, otherwise admins will NOT receive access-request emails.** With no recipient that has Daily digest turned on, no digest is sent.

Recipients are stored in the `email_notification_recipients` DynamoDB table, created by Terraform, and are managed from the Settings page in the admin UI. The table is empty after the first deploy. Each item has `id` (a UUID), `email` (lowercase), `sendAccessRequestNotifications` and `sendUsageReportNotifications` (booleans). The `EmailIndex` global secondary index is on `email`.

> **Note:** In the SES sandbox every recipient address must be individually verified, or those sends will fail and be logged as `"failed"`.

### Email logo

The email header loads `{APP_BASE_URL}/email-logo.png` from the admin UI's CloudFront distribution. `make deploy-admin-ui` uploads the file from `ui/admin/email-logo.png`. If it is missing, CloudFront's SPA fallback serves `index.html` for the image and mail clients show a broken image. The email still reads correctly without the logo.

> **Note:** `email-logo.png` must stay in `deploy-admin-ui`'s `--include` list. The sync uses `--delete`, so a file left off the list is removed from the bucket on the next deploy.

### Environment Variables

See [Email / SES in environment-variables.md](environment-variables.md#email--ses).

### IAM

Three Lambda roles need grants for sending email, all managed in Terraform.

**API role:**

- `ses:SendEmail` on the sender domain identity
- `cognito-idp:AdminGetUser` (to look up the approved user's email address)
- Read, write and delete on the `email_notification_recipients` table and its KMS key (the Settings page manages recipients)

**`cognito_post_confirmation` Lambda role:**

- `ses:SendEmail` on the sender domain identity
- `dynamodb:GetItem`, `Query` and `Scan` on the `email_notification_recipients` table and its indexes, plus `kms:Decrypt`, `DescribeKey` and `GenerateDataKey` on the table's key

**`usage-report` Lambda role:**

- `ses:SendEmail` on the sender domain identity (the `usage_report_ses` policy)
- Read access to the `email_notification_recipients` table and its KMS key (the shared `ddb_access_workers` policy)
- S3 read and write on the metrics bucket (already required for the report, and used for the digest marker)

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

To preview the digest against real data, run `make usage-report MONTH=current` from `documentai-api/`. It uses the deployed environment's settings, so it emails the real digest recipient list (and resends if the digest was already sent that day). Add `NO_DIGEST=1` to skip the email.

The access-request emails are sent by a Cognito trigger, which only runs in AWS. Locally they are covered by unit tests (`tests/jobs/test_cognito_post_confirmation_job.py`).

## Deliverability and Troubleshooting

- **SES production access:** required for each account that sends to real users (see the note under [Infrastructure](#infrastructure)).
- **DKIM:** enable Easy DKIM on the sending domain. A custom MAIL FROM domain lets SPF align with the From address as well.
- **DMARC:** publish a `_dmarc` TXT record for the sending domain (start with `p=none`). Without a policy, Gmail reports DMARC as failing and is more likely to file new-domain mail as spam.
- **Reputation:** a new sending domain with no history can land in spam at first even when authentication passes.
- **Failures are logged, not raised.** If users report no email, search the API Lambda logs for `Failed to send approval email`. For access-request emails, search the `cognito-post-confirmation` Lambda's logs for `Failed to send access request confirmation` or `Failed to send access request admin notification`. SES errors such as an unverified recipient (sandbox) or an invalid sender (for example, stray whitespace in the domain) appear in that entry's stack trace. SES sending statistics in the console can lag by several minutes, and SES does not keep message content.

## Security

- The sender domain is stored in SSM as a plain `String` (not a secret - it appears in email headers)
- User email addresses (approval and access-request confirmation) are not stored; they are fetched from Cognito at send time and discarded
- Recipient email addresses are stored in the `email_notification_recipients` DynamoDB table, encrypted with the table's KMS key
- SES IAM permissions are scoped to `ses:SendEmail` on `arn:aws:ses:<region>:<account>:identity/<domain>` only
- Recipient addresses are not written to logs

## Notes

- **Forgot password** - the Cognito forgot-password flow does not trigger the post-confirmation Lambda. No access-request emails are sent for password resets.
- **Cold start** - Cognito allows 5 seconds for a synchronous trigger before it times out. The `cognito_post_confirmation` Lambda is sized at 1024 MB. Warm invocations take about 0.3-0.7s, but cold starts also pay for the image's tracing extensions: in dev, init alone has measured 1.9-6.0s (about 2.6-6.8s end to end), so an occasional cold start can exceed the 5s limit and surface as an error on the confirm call. To check, query the trigger's `REPORT` lines in CloudWatch Logs Insights for `@initDuration`.
