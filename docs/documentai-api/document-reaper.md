# Document Reaper

The `document-reaper` Lambda finds documents stuck in a non-terminal processing status for more than one hour, checks BDA for the actual job status, and resolves them to a terminal state.

It runs on an hourly EventBridge schedule (`cron(0 * * * ? *)`).

## Why documents get stuck

The normal pipeline is: upload → `document-processor` → BDA → `bda-result-processor` → terminal status. A document can get stuck if:

- The `document-processor` Lambda crashed before invoking BDA (no `bdaInvocationArn` on the record)
- BDA completed but the `bda-result-processor` never ran or failed silently
- BDA itself failed or timed out

Without the reaper, these records stay in `PROCESSING` indefinitely and the client never sees a terminal status.

## What it does

Each run:

1. Queries the `processStatus` + `createdAt` GSI for all non-terminal statuses older than the stale threshold (default: 1 hour, set in `TTLDefaults.PROCESSING_REAPER_STALE_THRESHOLD_HOURS`)
2. For each stale record, checks whether a `bdaInvocationArn` exists and calls BDA's `GetDataAutomationStatus` if so
3. Applies a terminal status with a conditional write that refuses to overwrite a record the pipeline already completed:

| Condition | Applied status |
|---|---|
| No `bdaInvocationArn` | `TIMED_OUT` |
| BDA job not found | `TIMED_OUT` |
| BDA job completed (result never processed) | `FAILED` with reason `"BDA completed but result was never processed"` |
| BDA job failed | `FAILED` with BDA's reported status as the reason |
| BDA job still running | skipped (left in place) |

4. If the record belongs to a batch, increments the batch's `resolvedCount`
5. Emits a `StaleRecordsFound` metric to CloudWatch under the `DocumentAI/DocumentReaper` namespace

## IAM

- `dynamodb:GetItem`, `Query`, `UpdateItem` on `document_metadata` and `document_batches` (and their KMS keys)
- `bedrock-data-automation:GetDataAutomationStatus` (to check BDA job status)
- CloudWatch `PutMetricData` (via the shared `cloudwatch_ssm` policy)

## Observability

The reaper appears in the CloudWatch dashboard under Observability Lambdas. Each run logs the number of stale records found and the outcome for each one. Search CloudWatch Logs for `Reaper complete` to see per-run summaries, or `Resolved` / `Skipped` for per-document outcomes.

## Local development

The reaper runs against real DynamoDB and BDA - there is no local simulation. To test it manually against the dev environment, invoke the Lambda directly:

```bash
aws lambda invoke \
  --function-name <document-reaper-function-name> \
  --payload '{}' \
  /dev/stdout
```
