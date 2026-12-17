# DocumentAI Data Model

Reference for the DynamoDB tables behind DocumentAI, how they relate to each
other, and what to know before building on top of them (e.g. an external
management layer). Assembled from `infra/environments/dev/main.tf` and the
corresponding model/schema files in `documentai-api/src/documentai_api`.

For the request/processing flow, see the [architecture diagram](diagrams/architecture.mmd)
and [request lifecycle diagram](diagrams/request-lifecycle.mmd). Note the
architecture diagram currently focuses on the core upload -> extraction ->
metrics pipeline and doesn't depict the admin-console-driven tables covered
here (`document_batches`, `document_builds`, `extraction_rules`,
`document_categories`, `tenant_request_counts`).

All tables are `PAY_PER_REQUEST`, encrypted with a per-table KMS key, and have
point-in-time recovery enabled (see `infra/modules/nosql`).

## Entity relationships

![Data model ERD](media/diagrams/data-model-erd.svg)

_Note: DynamoDB does not have foreign keys. Every relationship in the diagram is
enforced in application code (mostly via `tenantId`), not by the database. The 
dotted lines in the diagram are mermaid's "non-identifying relationship" style, 
used here deliberately to signal a logical/app-enforced link rather than a real 
FK constraint._

The diagram source lives in [`diagrams/data-model-erd.mmd`](diagrams/data-model-erd.mmd).

## Table reference

### `document_metadata`

Core tracking record for every uploaded document - one row per file, updated
in place as it moves through preclassification, BDA extraction, and result
processing.

- **PK:** `fileName` (S)
- **GSIs:** `jobId` &middot; `externalDocumentId` &middot; `bdaInvocationId` &middot; `tenantId` + `createdAt` &middot; `processStatus` + `createdAt` &middot; `batchId`
- **TTL:** yes (`ttl`)
- Selected fields: `systemDocumentId`, `batchId`, `userProvidedDocumentCategory`, `apiKeyName`, `extractionMethod`, `fieldConfidenceScores`, `isDemo`, `isTestRun`, `isStandardForm`, `uploadMethod`, `uploadSource`, `externalDocumentId`, `externalSystemId`, `aiConsentFlag`
- Preclassification: `preclassificationCategory`, `preclassificationConfidence`, `preclassificationBlueprintMatchedType`, `preclassificationBlueprintMatchCategory`, `preclassificationMatchedStandardFormId`, `preclassificationMissingPages`
- Blur detection: `isDocumentBlurry`, `isDocumentBlurryReason`, `blurAnalysisFailed`, `wasBlurLlmInvoked`, `ocrAvgWordConfidence`, `documentWordCount`
- Extraction results: `responseCode`, `errorMessage`, `missingRequiredFieldList`, `requiredFieldList`, `matchedBlueprintName`, `bdaMatchedDocumentClass`, `extractionMethod`, `estimatedCost`
- Timing: `documentProcessorStartedAt`, `extractionStartedAt`, `extractionCompletedAt`, `totalProcessingTimeSeconds`, `s3InputWrittenAt`, `s3PreprocessingWrittenAt`
- S3 lifecycle: `s3InputPurgedAt`, `s3OutputPurgedAt` (stamped by `purged-file-processor` when S3 lifecycle expires the objects)
- GuardDuty malware scan: `malwareScanStartedAt`, `malwareScanStatus`, `malwareScanCompletedAt` (see [malware-scanning.md](malware-scanning.md))

### `tenants`

One row per tenant. Root of the multi-tenancy model - almost every other table "joins" back to this on `tenantId`.

- **PK:** `tenantId` (S)
- **GSIs:** none
- Fields: `displayName`, `primaryContact`, `isActive`, `extractionConfidenceFloor`, `maxWritesPerDay`, `maxWritesPerMonth`, `disabledBlueprintList`, `createdAt`, `updatedAt`

### `api_keys`

API key credentials for programmatic clients. Keyed by hash, raw key is never stored; scoped to a tenant.

- **PK:** `keyHash` (S)
- **GSIs:** `tenantId` + `apiKeyName` (TenantApiKeyNameIndex)
- Fields: `apiKeyName`, `tenantId`, `environment`, `isActive`, `expiresAt`, `lastUsed`, `createdBy`, `emailAddress`

### `tenant_request_counts`

Daily write counters per tenant, used to enforce `maxWritesPerDay` /
`maxWritesPerMonth` rate limits.

- **PK:** `tenantId` (S)
- **SK:** `date` (S)
- **GSIs:** none
- **TTL:** yes (`ttl`)
- Fields: `count`

### `audit_events`

Admin-console and API audit trail - who did what, to which resource, when.
Queryable by tenant, by action, or by actor. Every event is also written to a reserved `__global__` partition, which backs the super-admin all-events view. Events logged without a tenant are written only there. The two writes are not atomic, so the tenant partition is authoritative.

- **PK:** `tenantId` (S)
- **SK:** `timestamp#eventId` (S)
- **GSIs:** `action` + `timestamp#eventId` &middot; `actorEmail` + `timestamp#eventId`
- **TTL:** yes (`ttl`)
- Fields: `eventId`, `actorSub`, `actorEmail`, `action`, `targetType`, `targetId`, `metadata`
- Audited actions: `tenant.create/update/deactivate`, `key.create/revoke`, `user.approve/role.change/tenant.change/delete`, `document_category.create/update/deactivate`, `extraction_rule.update/delete`, `auth.login/logout`, `document.view/view_extracted_data/search/list/preview`

### `extraction_rules`

Per-tenant, per-document-type field requirements - which fields must be
present, which are optional, for extraction to be considered complete.

- **PK:** `tenantId` (S)
- **SK:** `documentType` (S)
- **GSIs:** none
- Fields: `requiredFields[]`, `optionalFields[]`, `blueprintArn`, `createdAt`, `updatedAt`

### `document_categories`

Per-tenant document type registry - drives classification routing and can be
auto-registered from observed uploads.

- **PK:** `tenantId` (S)
- **SK:** `categoryName` (S)
- **GSIs:** none
- Fields: `displayName`, `description`, `isActive`, `isAutoRegistered`, `processingPercentage`, `createdAt`, `updatedAt`

### `document_batches`

Groups multiple single-page uploads submitted together into one client-facing
batch, with aggregate status.

- **PK:** `batchId` (S)
- **GSIs:** `batchStatus` + `createdAt` &middot; `tenantId` + `createdAt`
- **TTL:** yes (`ttl`)
- Fields: `totalFiles`, `resolvedCount`, `category`, `apiKeyName`, `tenantId`, `errorMessage`, `updatedAt`

### `document_builds`

Assembles multiple uploaded pages into one logical multi-page document before
submission; one item per page under a shared `buildId`.

- **PK:** `buildId` (S)
- **SK:** `pageNumber` (N)
- **GSIs:** `tenantId` + `createdAt` &middot; `externalReferenceId` (ExternalReferenceIdIndex)
- **TTL:** yes (`ttl`)
- Fields: `originalFileName`, `category`, `s3Path`, `submittedAt`, `externalDocumentId`, `externalSystemId`, `aiConsentFlag`, `isBuildMetadata`, `apiKeyName`, `tenantId`, `uploadSource`

### `email_notification_recipients`

Recipients for admin notification emails (access-request alerts and the daily usage digest). Managed from the Settings page in the admin console.

- **PK:** `id` (S, UUID)
- **GSIs:** `email` (EmailIndex)
- **TTL:** none (hard-delete only)
- Fields: `email`, `sendAccessRequestNotifications` (bool), `sendUsageReportNotifications` (bool), `createdAt`, `updatedAt`

See [email-notifications.md](email-notifications.md) for how these preferences are used.

## Notes for building on top the existing model

- **No referential integrity.** Every cross-table link above (`tenantId`,
  `batchId`, `categoryName` <-> `documentType`) is convention, enforced in
  application code at write time - DynamoDB will not stop an orphaned
  `batchId` or a typo'd category name. Any external management UI that lets
  someone edit these needs its own validation.
- **`tenantId` is the universal join key.** A tenant-scoped view is a
  `Query` against a GSI on almost every table, not a table scan - that's why
  every multi-tenant table carries a `tenantId` GSI.
- **TTL tables self-delete.** `document_metadata`, `document_batches`,
  `document_builds`, `tenant_request_counts`, and `audit_events` all carry a
  `ttl` attribute and will disappear on their own schedule - anything that
  needs longer retention has to copy data out before TTL fires, not rely on
  the primary table as an archive.
- **`document_builds` is temporary by design.** It holds in-progress multi-page 
  assembly and is expected to be superseded by a single `document_metadata` record 
  once submitted - don't model it as a permanent parent of the document.
