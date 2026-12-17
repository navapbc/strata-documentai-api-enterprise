# Architectural Decision Log

This log lists the architectural decisions for DocumentAI API.

<!-- adrlog -- Regenerate the content by using "adr-log -i -e template.md". You can install it via "npm install -g adr-log" -->

* [ADR-2026-07-21](2026-07-21-tenant-write-rate-limiting.md) - Use DynamoDB Atomic Counters for Tenant Write Quota Enforcement
* [ADR-2026-07-22](2026-07-22-odt-upload-rejection.md) - Reject ODT Uploads with a Friendly Error Instead of Converting
* [ADR-2026-07-23](2026-07-23-per-category-processing-sampling.md) - Per-Category Document Processing Sampling
* [ADR-2026-08-06](2026-08-06-audit-log-actor-dropdown-source.md) - Audit Log Actor Dropdown: Use Cognito as the Sole Source
* [ADR-2026-08-14](2026-08-14-document-identity-model.md) - Defer the Document/Job Identity Split; Start Collecting `systemDocumentId` Now
* [ADR-2026-08-25](2026-08-25-blueprint-schema-preload.md) - Preload BDA Blueprint Schemas Instead of Fetching Them at Request Time
* [ADR-2026-08-31](2026-08-31-deprecate-wait-endpoints.md) - Deprecate Synchronous /wait Endpoints
* [ADR-2026-09-29](2026-09-29-ocr-mapping-model-selection.md) - Use Nova Pro, Not Lite/Micro, for OCR Mapping
* [ADR-2026-11-16](2026-11-16-pdf-classification-compression.md) - Rasterize oversized scan PDFs before Bedrock classification
* [ADR-2026-12-03](2026-12-03-textract-standard-forms.md) - Use Textract AnalyzeDocument for Fixed-Layout Standard Forms Instead of BDA
* [ADR-2026-12-04](2026-12-04-text-match-preclassification.md) - Text-match preclassification for standard forms
* [ADR-2026-12-15](2026-12-15-guardduty-async-malware-scan.md) - Process Documents Immediately; Apply Malware Quarantine Asynchronously

<!-- adrlogstop -->

For new ADRs, please use [template.md](template.md) as basis.
More information on MADR is available at <https://adr.github.io/madr/>.
General information about architectural decision records is available at <https://adr.github.io/>.