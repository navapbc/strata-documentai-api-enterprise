# DocumentAI API

Python API for document processing, classification, and data extraction using AWS Bedrock Data Automation.

## Overview

A serverless document processing system deployed as a Lambda container. Handles document upload, intelligent classification, field extraction, multi-tenant API key management, and admin operations.

## Architecture

The system follows an event-driven architecture:

![Architecture diagram](../docs/documentai-api/media/diagrams/architecture.svg)

The diagram source lives in [`architecture.mmd`](../docs/documentai-api/diagrams/architecture.mmd).

**Processing Flow:**
1. Document uploaded via API endpoint, stored in S3, metadata written to DynamoDB
2. EventBridge triggers Document Processor Lambda, which preclassifies the document and dispatches it to an extraction path (the Dispatch box in the diagram)
3. **Standard forms** (when preclassification matches a known standard form; takes priority over every other path): machine-filled PDFs with AcroForm fields are read inline by the Document Processor. Otherwise it starts an async Textract `StartDocumentAnalysis` job, Textract publishes completion to SNS, and the Form Result Processor reads the blocks, writes the result to the S3 output bucket, then classifies it and updates DynamoDB. BDA and OCR / LLM mapping are skipped
4. **BDA (default):** Document Processor invokes Bedrock Data Automation with tenant-specific blueprint, BDA writes results to the S3 output bucket, and EventBridge triggers BDA Result Processor to extract fields and update DynamoDB
5. **Identity documents** (only when `textract-identity-enabled`, default off): Document Processor runs Textract AnalyzeID inline, writes the result to the S3 output bucket, then classifies it and updates DynamoDB itself, skipping BDA. If AnalyzeID fails or doesn't handle the document, it falls through to BDA
6. **OCR / LLM mapping** (only when `ocr-mapping-enabled`, default off, or for [extraction-compare](#extraction-compare) jobs, and only for documents with a matched blueprint type): runs alongside the primary path
7. Metrics emitted to SQS whenever a record reaches a terminal status (the dotted line in the diagram) → Metrics Processor → S3 (Parquet) → Glue
8. Document Reaper runs hourly, finds records stuck in non-terminal states, checks BDA status, and resolves them to `timed_out` or `failed`

The request lifecycle across these components, from upload to metrics:

![Request lifecycle diagram](../docs/documentai-api/media/diagrams/request-lifecycle.svg)

Standard forms (async Textract, completion via SNS) and identity documents (Textract AnalyzeID):

![Textract paths diagram](../docs/documentai-api/media/diagrams/textract-paths.svg)

The BDA path and the OCR / LLM mapping path that runs alongside it:

![BDA and OCR mapping paths diagram](../docs/documentai-api/media/diagrams/bda-and-ocr-paths.svg)

The diagram sources live in [`request-lifecycle.mmd`](../docs/documentai-api/diagrams/request-lifecycle.mmd), [`textract-paths.mmd`](../docs/documentai-api/diagrams/textract-paths.mmd), and [`bda-and-ocr-paths.mmd`](../docs/documentai-api/diagrams/bda-and-ocr-paths.mmd).

For the DynamoDB table structure behind the pipeline, see [data-model.md](../docs/documentai-api/data-model.md).

## Features

- **Bedrock Data Automation** - Multi-project BDA with per-category blueprint routing
- **Multi-tenant** - API key auth (DynamoDB-backed) with tenant isolation
- **Admin API** - Tenant, user, API key, extraction rule, and document category management
- **Cognito JWT auth** - Admin endpoints secured with Cognito User Pool tokens
- **Metrics pipeline** - SQS → Lambda → S3 Parquet → Glue with partition projection
- **Audit logging** - All admin actions recorded
- **Multi-format** - PDF, JPEG, PNG, TIFF support; HEIC, WebP and other non-native formats are auto-converted
- **Async upload** - Upload returns a job ID immediately; poll `GET /v1/documents/{job_id}` for the result

## File Requirements

| Format | Max Size |
|--------|----------|
| PDF, DOC, DOCX | 500 MB |
| JPEG, PNG | 500 MB |
| TIFF, HEIC, HEIF, WebP, BMP, GIF | 500 MB |

- TIFF, HEIC, HEIF, WebP, BMP, and GIF are automatically converted to PNG before processing
- Images over 5 MB are optimized before extraction; a file still too large afterwards is rejected
- PDFs > 5 pages are trimmed to first 5 (set by `UploadLimits.MAX_PAGES_PER_DOCUMENT` in `documentai_api/constants/defaults.py`)
- Documents must not be password-protected
- Minimum 50 characters of text content

## Prerequisites

- Python 3.11+
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- Docker & Docker Compose (for local dev)
- Make

## Quick Start

```bash
cp local.env.example .env  # First time only
make env-from-aws          # Required for document upload; optional otherwise - see below
make init                 # Build Docker containers
make start                # Start API at localhost:8000
```

`POST /v1/documents` requires deployed AWS resources. The `documentai-*-local` placeholders in `.env` do not point at anything real. `make env-from-aws` (requires an AWS profile with dev account access) wires in the real dev bucket, table, and BDA project. See [document-processing.md](../docs/documentai-api/document-processing.md#local-development) for details.

Or without Docker:

```bash
make init-local
export RUN_CMD_APPROACH=local
make start-local
```

## Development Commands

### Using Make (macOS/Linux)

| Command | Description |
|---------|-------------|
| `make init` | Build Docker containers |
| `make env-from-aws` | Point local `.env` at real dev AWS resources (needs an AWS profile with dev access) |
| `make start` | Start services (detached) |
| `make run-logs` | Start with log output |
| `make check` | Run all checks (format, lint, test, test-audit) |
| `make test` | Run pytest suite |
| `make test-coverage` | Tests with coverage report |
| `make test-parallel` | Tests in parallel |
| `make lint` | Ruff linter |
| `make format` | Ruff formatter |
| `make postman` | Regenerate Postman collection from OpenAPI spec |

### Without Make (Windows PowerShell, etc.)

Make targets are thin wrappers over `uv`, so run the underlying commands directly (from `documentai-api/`):

| Task | Command |
|------|---------|
| Tests | `uv run --frozen pytest` (add `-n auto` to run in parallel) |
| Tests with coverage | `uv run --frozen pytest --cov=src/documentai_api --cov-branch --cov-report=term-missing` |
| Format | `uv run --frozen ruff format .` |
| Lint (auto-fix) | `uv run --frozen ruff check --fix .` |
| Type check | `uv run --frozen mypy src` |
| Lockfile up to date | `uv lock --check` |
| Dev server with reload | `uv run --frozen uvicorn documentai_api.app:app --reload` |
| Export OpenAPI spec | `uv run --frozen export-openapi` |

The Make targets that use Docker, bash, or the AWS CLI (`openapi-spec`, `postman`, `diagrams`, deploys) are not covered here; use WSL or Git Bash for those.

## Configuration

### Required Environment Variables

Set by infrastructure on deploy:

| Variable | Description |
|----------|-------------|
| `DOCUMENTAI_INPUT_LOCATION` | S3 bucket for uploads |
| `DOCUMENTAI_OUTPUT_LOCATION` | S3 bucket for BDA results |
| `DOCUMENTAI_DOCUMENT_METADATA_TABLE_NAME` | DynamoDB documents table |
| `BDA_PROJECT_ARN` | Bedrock Data Automation project ARN |
| `BDA_PROFILE_ARN` | BDA profile ARN |
| `BDA_REGION` | AWS region for BDA |
| `API_AUTH_ENABLED` | Enable DynamoDB-backed auth. Defaults to `false` (insecure single-key dev mode); **must be `true` for any hosted/production deploy** - see [api-authentication.md](../docs/documentai-api/api-authentication.md) |
| `API_KEYS_TABLE_NAME` | DynamoDB API keys table |
| `COGNITO_USER_POOL_ID` | Cognito User Pool ID (admin auth) |
| `OCR_MAPPING_QUEUE_URL` | SQS queue URL for OCR mapping processor (required for OCR/LLM mapping path) |

### Optional

| Variable | Default | Description |
|----------|---------|-------------|
| `API_AUTH_CACHE_TTL` | `300` | API key cache TTL (seconds) |
| `API_AUTH_INSECURE_SHARED_KEY` | - | Static API key for local dev (bypasses DynamoDB) |
| `HOST` | `localhost` | API host |
| `PORT` | `8000` | API port |
| `ENVIRONMENT` | `local` | Environment name |

> **Local dev**: The default `.env` (copied from `local.env.example`) sets `API_AUTH_INSECURE_SHARED_KEY=local-dev-key`, which enables a static key bypass without DynamoDB. Use `API-Key: local-dev-key` in requests.

## API Endpoints

Full API documentation is available at `/docs` (Swagger UI) and `/openapi.json` when the server is running. A snapshot is committed at [docs/documentai-api/spec/openapi.json](../docs/documentai-api/spec/openapi.json) - regenerate with `uv run export-openapi`.

A [Postman collection](../docs/documentai-api/spec/DocumentAI.postman_collection.json) is committed with local-dev defaults pre-configured (baseUrl `localhost:8000`, `API-Key: local-dev-key`). Import it directly or regenerate with `make postman`.

Runtime behavior can be toggled without redeploying via [feature flags](../docs/documentai-api/feature-flags.md) stored in SSM Parameter Store. Response codes are documented in [response-codes.md](../docs/documentai-api/response-codes.md).

### API overview

Endpoints grouped by OpenAPI tag. The diagram is generated from the committed spec by `make openapi-spec`.

![API tree](../docs/documentai-api/media/diagrams/api-tree.svg)

### Document Processing (API-Key auth)

```bash
# Async upload
curl -X POST http://localhost:8000/v1/documents \
  -H "API-Key: your-key" \
  -F "file=@document.pdf" \
  -F "category=income"

# Poll for result
curl http://localhost:8000/v1/documents/<job_id> \
  -H "API-Key: your-key"
```

The `category` field must match a configured document category for the tenant.

### Routes by auth scheme

See `/docs` for the complete list. Routes grouped by auth method:

**API-Key header** (ingestion / client-facing):
- `/v1/documents`, `/v1/documents/{job_id}`, `/v1/documents/search`
- `/v1/documents/batch`, `/v1/batches/{batch_id}`
- `/v1/documents/presigned-url`
- `/v1/builds`

**Cognito JWT** (admin console):
- `/v1/admin/*` - api-keys, tenants, users, audit-log, documents, document-categories, extraction-test

**Dual auth (either)**:
- `/v1/config/extraction-rules`
- `/v1/dictionary/*`
- `/v1/metrics`
- `/v1/me`

**Unauthenticated**:
- `/health`

### Creating Tenants

Tenants can be created via:
- **Admin API**: `POST /v1/admin/tenants`
- **CLI**: `uv run tenants create --tenant-id my-tenant --display-name "My Tenant"`
- **Make**: `make tenant TENANT=my-tenant DISPLAY_NAME="My Tenant"`

Additional CLI commands: `tenants list`, `tenants deactivate`.

### Creating API Keys

API keys can be created via:
- **Admin UI**: Keys → Create Key
- **Admin API**: `POST /v1/admin/api-keys`
- **CLI**: `uv run api-keys generate --api-key-name my-service --environment dev`

Additional CLI commands: `api-keys list`, `api-keys deactivate`.

### Aggregating Metrics

The metrics aggregator runs on a daily schedule in Lambda. To run it on demand against a deployed environment:

```bash
make metrics-agg DATE=2025-01-15                        # Single date
make metrics-agg DATE=2025-01-01 END=2025-01-31         # Date range
make metrics-agg-last-n-days DAYS=7                     # Last N days from today
make metrics-agg DATE=2025-01-15 OVERWRITE=1            # Force overwrite existing
```

Requires AWS access and `DDB_EXPORT_BUCKET_NAME` set in the environment.

> **Note:** `metrics-agg-last-n-days` uses macOS `date -v` syntax. On Linux use `date -d "N days ago"` directly or run via the CLI: `uv run --frozen metrics_aggregator backfill <start> <end>`.

### Generating Usage Reports

A per-tenant monthly usage report (pages, bytes, Bedrock tokens) is produced by a
scheduled Lambda (`usage-report`) that runs daily at 06:00 UTC. The daily usage digest email
is sent separately by the `usage-digest` Lambda, which reads these files (see
[Manually sending the daily digest email](#manually-sending-the-daily-digest-email)).

There are two ways to run it on demand against a deployed environment. Both need AWS
access (set `AWS_PROFILE`) and neither needs any exported variables. `MONTH` is `YYYY-MM`,
`current` or `previous`.

```bash
# Run locally with your checked-out code and credentials
make usage-report MONTH=current

# Invoke the deployed Lambda (same code and role as the schedule); MONTH defaults to current
make usage-report-lambda
```

- **`make usage-report`** reads the bucket, Glue database, table and Athena workgroup from the
  deployed Lambda's own environment, runs the Athena query locally, and writes
  `usage-report/month=<MONTH>/report.json` to the metrics bucket.
- **`make usage-report-lambda`** behaves exactly like the schedule. Use it to test what is
  deployed.

> **Note:** Running this overwrites the existing report for that month. The report can
> only cover data still in the raw metrics table - if S3 lifecycle rules have archived
> or expired older records, those months will be incomplete or empty.

### Manually sending the daily digest email

The `usage-digest` Lambda runs hourly and sends yesterday's digest once the send time set on
the Settings page has passed (see
[email-notifications.md](../docs/documentai-api/email-notifications.md#usage-digest)).
To send it on demand against a deployed environment (needs `AWS_PROFILE`, no exported variables):

```bash
# Run locally with your checked-out code; sends yesterday's digest now, even if already sent
make usage-digest

# Invoke the deployed Lambda; same, but runs the deployed code
make usage-digest-lambda

# Send another completed UTC day (yesterday or earlier)
make usage-digest-lambda DATE=2026-12-15
```

Both email the environment's real digest recipient list. "Yesterday" is the previous UTC day,
and its report isn't written until 06:00 UTC, so in the US evening a run can report
`skipped_report_pending`; use `DATE=` for the day before. Add `RESPECT_SCHEDULE=1` (without
`DATE`) to apply the send time and the once-per-day marker like the hourly run does. Weekly and monthly recipients are included only when their frequency is due today.

To preview a weekly or monthly digest without emailing the recipient list, test-send it to one
address. It ignores the recipient list, the send time and the sent markers (so it never blocks
the real send):

```bash
make usage-digest TO=you@example.com FREQUENCY=weekly   # the 7 days ending yesterday
make usage-digest TO=you@example.com FREQUENCY=monthly DATE=2026-11-30   # all of November
```

`make usage-digest-lambda` accepts the same `TO`, `FREQUENCY` and `DATE`, and runs the deployed
code with the Lambda's own role. There `TO` must already be on the recipients list, so a Lambda
invoker can't send usage data to an arbitrary address. The result
shows `digest_status`, for example `sent`, `skipped_not_due` or `skipped_already_sent`.

## Extraction Compare

The extraction compare tool runs a document through both the primary extraction path (BDA or Textract Identity) and the Textract OCR / LLM mapping path in parallel, then produces a side-by-side accuracy, cost, and speed comparison.

**How it works:**
1. `POST /v1/admin/extraction-compare` submits a document with `is_compare=true`, which forces both paths to run regardless of feature flags
2. Document Processor calls Textract AnalyzeDocument (layout OCR) synchronously, enqueues the result to the OCR Mapping SQS queue, and invokes BDA as normal
3. OCR Mapping Processor consumes the queue, runs LLM field mapping via Bedrock, and writes results to `apiResponsesByMethod` in DynamoDB alongside the BDA result
4. `GET /v1/admin/extraction-compare/{job_id}` returns both results with a cost breakdown by reason bucket (`primary`, `ocrMapping`, `shared`)

**Running the e2e comparison suite:**

```bash
make test-extraction-compare          # Run against all documents in tests/e2e/compare-files/
make regen-extraction-compare-summary # Regenerate markdown from existing .data.json sidecars
make extraction-compare-charts        # Re-render Vega-Lite chart specs to PNG
```

Results are written to `tests/e2e/results/extraction_compare/`:
- `extraction_compare_summary.md` - top-level summary with cost/speed/accuracy stats and charts
- `md/` - per-document breakdown with field-level comparison table
- `data/` - raw `.data.json` sidecars (source of truth for regen)
- `charts/` - Vega-Lite specs and rendered PNG charts

Requires a deployed environment with `OCR_MAPPING_QUEUE_URL` set and the OCR Mapping Processor Lambda deployed.

## Testing

Most tests use pytest with moto for AWS service mocking - no real AWS infrastructure required. Tests are split into three tiers via pytest markers:

- **unit** (default): fast, moto-backed or pure-logic tests.
- **integration** (`-m integration`): also moto-backed; run separately from the default suite.
- **e2e** (`-m e2e`): run against **real deployed AWS** and a live API. Requires `.env.e2e` (generated from Lambda env vars) and are excluded from the default run.

> ⚠️ .env.e2e is generated from live Lambda env vars and contains real dev AWS account, API Gateway, bucket, and table identifiers. It's gitignored (both root and `documentai-api/.gitignore`) and _must not be committed_.

```bash
make test                                          # Unit suite (excludes integration + e2e)
make test args=tests/routers/test_documents.py     # Specific file
make test args="tests/routers/test_auth.py::test_verify_api_key_valid"  # Specific test
make test args="-m integration"              # Integration (moto) tests
make test-e2e                                # E2E tests against real AWS (regenerates .env.e2e)
```

E2E tests create documents under a dedicated per-worker tenant (`e2e-test-tenant-<worker>`, e.g. `-local` serially or `-gw0` under `-n`), so parallel workers never wipe each other's data. Cleanup (deleting those documents from DynamoDB/S3) is **opt-in** - set `E2E_WIPE_TENANT=1` to enable it; otherwise test data is left in place.

Smoke tests delete their seeded DDB records after each run. Set `E2E_KEEP_RECORDS=1` to skip deletion and leave records in place for post-run inspection.

## Project Structure

```
src/documentai_api/
├── main.py                         # Lambda + CLI entry point
├── app.py                          # FastAPI app + router registration
├── annotations.py                  # Shared type annotations (AuthMethod, etc.)
├── routers/                        # FastAPI routers (one file per endpoint group)
│   ├── documents.py                # Document upload/status endpoints
│   ├── batch.py                    # Batch upload endpoints
│   ├── presigned.py                # Presigned URL endpoints
│   ├── build.py                    # Document build/assembly endpoints
│   ├── api_keys.py                 # API key admin endpoints
│   ├── tenants.py                  # Tenant admin endpoints
│   ├── users.py                    # User admin endpoints
│   ├── audit_log.py                # Audit log endpoints
│   ├── admin_documents.py          # Document viewer endpoints
│   ├── document_categories.py      # Category admin endpoints
│   ├── extraction_rules.py         # Extraction rule config endpoints
│   ├── extraction_test_runner.py   # Extraction test runner endpoints
│   ├── dictionary.py               # Schema/field dictionary endpoints
│   ├── metrics.py                  # Metrics query endpoints
│   ├── demo.py                     # Demo endpoints
│   ├── search.py                   # Document search endpoints
│   ├── evaluation.py               # Evaluation endpoints
│   ├── auth_events.py              # Auth event endpoints
│   ├── me.py                       # Current user endpoint
│   └── admin_usage.py              # Admin usage endpoints
├── extractors/                     # Parse raw extraction output, return ExtractionResult
├── pipeline/                       # Top-level orchestration (calls processors, classifiers, finalizes responses)
│   ├── bda.py                      # BDA result pipeline: process → classify
│   ├── document_lifecycle.py       # Pre-extraction pipeline: preclassification, blur, Textract routing
│   ├── jobs.py                     # Async job polling with timeout
│   └── uploads.py                  # Upload dispatch with error classification
├── classifiers/                    # Classification + response building
│   ├── document_classification.py  # classify_as_* functions, writes terminal DDB status
│   └── api_response.py             # build_v1_api_response, finalize_v1_response
├── processors/                     # Extraction result processing, return ProcessorResult
│   ├── bda.py                      # Parse BDA output → ProcessorResult
│   └── textract.py                 # Parse Textract output → ProcessorResult
├── readers/                        # Extraction result readers (BDA, Textract)
├── dtos/                           # Internal data transfer objects
├── mappings/                       # Textract field mappings
├── config/
│   ├── constants.py                # App constants (categories, limits, statuses)
│   └── env.py                      # Environment variable enum + Pydantic settings
├── jobs/
│   ├── document_processor/         # EventBridge → process upload → invoke BDA
│   ├── bda_result_processor/       # EventBridge → extract fields → update DDB
│   ├── metrics_processor/          # SQS → write Parquet to S3
│   ├── ocr_mapping_processor/      # SQS → Textract OCR blocks → LLM field mapping
│   ├── metrics_aggregator/         # Scheduled → aggregate daily metrics
│   ├── document_reaper/            # Scheduled → resolve stuck non-terminal records
│   ├── usage_report/               # Scheduled → per-tenant usage report via Athena
│   └── usage_digest/               # Scheduled (hourly) → daily usage digest email
├── services/
│   ├── s3.py                       # S3 client
│   ├── ddb.py                      # DynamoDB client
│   ├── bda.py                      # Bedrock Data Automation client
│   ├── bedrock.py                  # Bedrock runtime client
│   ├── cognito.py                  # Cognito admin operations
│   ├── sqs.py                      # SQS client
│   └── ssm.py                      # SSM Parameter Store client
├── models/                         # Pydantic request/response models
├── schemas/                        # DynamoDB field name enums
├── logging/                        # Structured logging config
├── utils/
│   ├── auth.py                     # API key auth + get_user_context_with_fallback
│   ├── jwt_auth.py                 # Cognito JWT validation
│   ├── base_crud_table.py          # DynamoDB CRUD base class
│   ├── base_readonly_table.py      # DynamoDB read-only base class
│   ├── pagination.py               # Cursor-based pagination
│   ├── tenant_access.py            # Tenant scoping/validation
│   ├── bda_invoker.py              # BDA invocation logic
│   └── ...                         # S3, PDF, image, zip, upload utils
└── cli/
    ├── api_keys.py                 # API key management CLI
    ├── tenants.py                  # Tenant management CLI
    └── export_openapi.py           # Export OpenAPI spec
tests/
├── conftest.py                     # Shared fixtures (moto, test client)
├── helpers/                        # Test utilities
├── routers/                        # Router endpoint tests
├── jobs/                           # Job handler tests
├── e2e/                            # E2E tests against real deployed AWS (make test-e2e)
└── ...                             # Mirrors src/ layout (extractors/, processors/, classifiers/, pipeline/, utils/, etc.)
```

Jobs are packaged in the same container image with separate Lambda handler entry points configured by the infrastructure.

## Deployment

Deployed as a Lambda container image via the infrastructure in `infra/`:

```bash
# From repo root
make deploy-infra
```

This builds the Docker image from `Dockerfile.lambda`, pushes to ECR, and deploys via Terraform. Environment variables are set by the infrastructure modules.
