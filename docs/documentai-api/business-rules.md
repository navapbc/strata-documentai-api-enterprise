# DocumentAI Business Rules

DocumentAI is a document processing service that evaluates and extracts information from uploaded documents.

DocumentAI is **not** a policy engine and does **not** make final eligibility decisions. It applies configured document rules and returns explainable results that can support customer self-service and worker review.

DocumentAI is designed to be reused across many offices, programs, and states.

## What DocumentAI evaluates

Before extraction, the platform runs several automated checks on every uploaded document:

- **File validity** - is the file processable? Password-protected PDFs and unsupported formats are rejected immediately.
- **Malware** - files are scanned by GuardDuty S3 Malware Protection in parallel with processing. A flagged file is quarantined and all artifacts are deleted. See [malware-scanning.md](malware-scanning.md).
- **Blur detection** - image documents are checked for blur before extraction. A blurry document wastes downstream processing and produces unreliable results. Blur rejection is controlled by the `enforce-blur-rejection` feature flag. See [blur-detection.md](blur-detection.md).
- **Document type** - preclassification determines whether the document matches the category the client specified at upload, and routes it to the appropriate extraction blueprint. See [preclassification.md](preclassification.md).
- **Multi-document detection** - the platform flags uploads where more than one distinct document appears on a single page, or where pages of a multipage upload belong to different document instances.
- **Field extraction** - BDA or Textract extracts fields from the document. Extraction rules control which fields are required, which are optional, and which are excluded entirely for a given tenant and document type. See [extraction-rules.md](extraction-rules.md).
- **Confidence** - per-field confidence scores are returned with every result. A document where the average field confidence falls below the tenant-configured confidence floor is flagged as low-confidence. Fields that lack geometry and have very low confidence are treated as absent.

Every check produces a `responseCode` in the result. See [response-codes.md](response-codes.md) for the full list.

## What DocumentAI does not do

- Define program policy
- Approve, deny, close, sanction, or terminate benefits
- Replace human judgment
- Use AI output as the sole basis for adverse action
- Hard-code state, agency, or program policy into the core service

DocumentAI supports document review. It does not replace the eligibility system or human review.

## Configurable rules

Because different programs have different policies, DocumentAI does not hard-code every business rule into the core service. Customers configure rules through the admin console:

- **Extraction rules** - required fields, optional fields, and excluded fields per tenant and document type. See [extraction-rules.md](extraction-rules.md).
- **Confidence floor** - per-tenant floor for document-level confidence. Documents whose average field confidence is below the floor are flagged as low-confidence.
- **Document categories** - the document types a tenant processes, including per-category processing sampling rates.
- **Rate limits** - per-tenant daily and monthly write quotas.
- **Feature flags** - blur rejection enforcement, blueprint matching, identity document routing, and others. See [feature-flags.md](feature-flags.md).

## Learn more

- [Admin console](../../ui/admin/README.md) - manage tenants, users, API keys, document categories, and rules
- [Extraction rules](./extraction-rules.md) - required, optional, and excluded fields by tenant and document type
- [Response codes](./response-codes.md) - the full list of result codes and what they mean
- [Preclassification](./preclassification.md) - how document type is determined before extraction
- [Blur detection](./blur-detection.md) - how blurry documents are detected and handled
- [Malware scanning](./malware-scanning.md) - how uploaded files are scanned for malware
- [Feature flags](./feature-flags.md) - runtime toggles that control platform behavior
