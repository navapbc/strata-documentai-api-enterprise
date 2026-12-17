# Purged File Processor

The `purged-file-processor` Lambda stamps `s3InputPurgedAt` or `s3OutputPurgedAt` on a document's DynamoDB record when S3 removes the file via a lifecycle expiration rule.

It is triggered by EventBridge S3 Object Deleted (Lifecycle Expiration) events on both the input and output buckets.

## Why it exists

S3 lifecycle rules expire input files after 30 days and output files after 30 days. Without this Lambda, there would be no record of when the underlying files were deleted - the DynamoDB record would still exist (with its own TTL) but with no indication that the S3 objects are gone. The timestamps are useful for auditing data retention and for diagnosing cases where a document record exists but its artifacts are no longer accessible.

## What it does

For each S3 lifecycle expiration event:

1. Determines which bucket fired the event (input or output)
2. Parses the `fileName` from the object key:
   - Input key format: `input/{tenant_id}/{fileName}`
   - Output key format: `processed/{tenant_id}/{fileName}/...`
3. Writes `s3InputPurgedAt` or `s3OutputPurgedAt` to the DynamoDB record using the event's own `time` field (when S3 actually expired the object, not when the Lambda ran)
4. Logs a skip if no DDB record exists - this is expected when the DynamoDB TTL fires before the S3 lifecycle rule, or when the key resolves to a non-document segment (e.g. a truncated copy written during preprocessing)

## IAM

- `dynamodb:UpdateItem` on `document_metadata` (and its KMS key) only - the Lambda writes a single field and reads nothing

## Observability

The purged-file-processor appears in the CloudWatch dashboard under Observability Lambdas and has a DLQ. A message landing in the DLQ means the Lambda failed to stamp the record after retries - check CloudWatch Logs for the object key and error.

## S3 lifecycle configuration

Lifecycle rules are defined in Terraform (`infra/environments/dev/main.tf`) on the input and output bucket modules:

| Bucket | Prefix | Expiration |
|---|---|---|
| Input | `input/` | 30 days |
| Input | `preprocessing/` | 30 days |
| Output | all objects (`processed/` and the demo prefix) | 30 days |

The `test-runner/` prefix on the input bucket also has a 30-day rule but those objects are not document records and the purged-file-processor skips them (no matching DDB record).
