# Test Documents

This folder contains fake, synthetic sample documents used only for testing DocumentAI
functionality, including document classification and data extraction.

These files do not contain real customer, applicant, employer, or agency data. To make
their test-only purpose clear:

- File names are prefixed with a `synthetic-` label.
- Document images are watermarked as sample documents or include the word "sample" in
  the image.

The documents are intended only to support local development, automated testing, and
demonstration workflows.

## Folder layout

- `happy-path/` - documents expected to classify and extract successfully.
- `unhappy-path/` - documents expected to fail, be rejected, or otherwise not
  classify cleanly (corrupted, illegible, wrong type, etc.). See its
  [README](unhappy-path/README.md) for how to add new cases.
- `blur/` - documents specifically exercising blur detection.
- `standard-forms/` - fillable and flat copies of standard government forms (WH-380-E, WH-380-F).
- `requires-conversion/` - documents in formats that require conversion before processing (HEIC, WebP, etc.).

`expected.json` keys every fixture by its path relative to this folder (e.g.
`unhappy-path/synthetic-corrupted-scan.jpg`), and
`tests/e2e/test_app_documents.py` automatically parametrizes a test for every
entry with `"e2eEnabled": true` - no code changes are needed to add more
documents to any of these folders.

## expected.json schema

Each entry is keyed by the fixture's path relative to this folder. The fields are:

| Field | Required | Description |
|---|---|---|
| `e2eEnabled` | yes | `true` to include in the e2e suite; `false` to disable. Use `false` for known-flaky or known-broken cases, always with a `//` comment explaining why. |
| `contentType` | yes | MIME type of the fixture file. |
| `responseCode` | yes | Expected `responseCode` in the DynamoDB record after processing. |
| `bdaMatchedDocumentClass` | yes | Expected `bdaMatchedDocumentClass`. `null` for documents that don't reach BDA or don't match a blueprint. |
| `preclassificationCategory` | yes | `"present"` if a preclassification category is expected, `null` if preclassification is skipped (e.g. password-protected). |
| `isDocumentBlurry` | yes | Expected `isDocumentBlurry` value. |
| `isPasswordProtected` | yes | Expected `isPasswordProtected` value. |
| `compareEnabled` | no | `true` to include in extraction comparison runs (`make run-extraction-compare-fixtures`). Only meaningful for documents that reach BDA extraction. |
| `skipBda` | no | `true` when the document is expected to reach a terminal status without invoking BDA (e.g. no matching BDA project for the preclassification category). The e2e test skips the `bdaOutputS3Uri` assertion for these. |
| `requiredFieldsForExtraction` | no | List of field names to seed as required extraction rules for the e2e tenant before uploading. Used for `101` (missing fields) test cases. |
| `rerunsOverride` | no | Integer. Overrides the default pytest-rerunfailures count for this specific fixture. Use for cases that are genuinely non-deterministic at the BDA/preclassification level, with a `//` comment explaining the observed flakiness. |
| `//` | no | JSON doesn't support comments; this key is the convention for documenting why a fixture is disabled, flaky, or otherwise notable. Always include one when setting `e2eEnabled: false` or `rerunsOverride`. |

## Why synthetic documents are in this public repository

We include synthetic test documents in this public repository so users can run tests and
understand expected document-processing behavior without needing access to private data.

This approach aligns with the privacy risk reduction practices described in
[NIST SP 800-188, *De-Identifying Government Datasets: Techniques and Governance*](https://csrc.nist.gov/pubs/sp/800/188/final).
Nava Labs has evaluated disclosure risks and identified the approach outlined above as
optimal for minimizing risk when releasing de-identified or synthetic data.

## Reporting a concern

If you believe a test document contains sensitive, realistic, or inappropriate
information, please [open an issue](https://github.com/navapbc/strata-documentai-api-enterprise/issues)
so we can review and remove or replace it.
