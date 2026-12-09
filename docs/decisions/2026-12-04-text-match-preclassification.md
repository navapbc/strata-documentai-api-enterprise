# Text-match preclassification for standard forms

- Status: accepted
- Date: 2026-12-04

Technical Story: WH-380-E and WH-380-F uploads were paying two Bedrock calls (preclassification and blueprint matching) that could be skipped - the forms carry unique printed phrases that identify them without vision.

## Context and Problem Statement

Before sending a document to Bedrock, we attempt a cheap text-only match against the standard form registry. Each form revision declares `key_phrases`: groups of phrases, one group per significant page, that identify that revision. The text comes from three places depending on the upload:

- **PDF with a text layer:** pypdf reads the embedded text at near-zero cost, in about 0.3s.
- **Image-only PDF (a scan saved as PDF):** OCR is run at upload time and embedded as a text layer, so pypdf then finds it. See Decision 4.
- **Image upload (PNG, JPEG):** the OCR lines from the blur-detection step are matched after the fact. See Decision 5.

If a match is found on the first two paths, both Bedrock calls are skipped entirely and the document is routed directly to the standard-form pipeline. On the image path the Bedrock calls have already started, so the match fixes routing but saves no cost or latency.

## Decision Drivers

- Bedrock classification adds roughly 5-9s of latency for a multi-page scan and a per-document token cost; standard forms are a high-volume path
- The forms carry printed phrases that are unique enough to identify them without vision
- A false positive (non-form routed to the form pipeline) is more harmful than a miss (form falls through to Bedrock)
- Never rely on user-supplied input (such as the declared document category) to decide routing
- Most uploads are not standard forms, so a change must not add latency to the common non-form case

## Decisions

### 1. Skip all Bedrock calls on a text-match hit (PDF paths)

When `try_text_match_standard_form` returns a match for a PDF, `_run_preclassification` returns immediately without calling Bedrock at all - neither preclassification nor blueprint matching. This means the following checks are not performed:

- **Multi-document detection** (`max_document_count_on_page > 1`): not applicable - a text match confirms the document is a known single form, not a bundle.
- **Multipage inconsistency** (`has_multipage_inconsistency`): not applicable - the phrases span the whole document; a match already implies the pages are consistent.
- **Category mismatch** (`category_match`): text evidence beats the user-supplied category. If the phrases match WH-380-E, the document is WH-380-E regardless of what the user declared.
- **Blueprint matching**: also skipped. The text match identifies the form revision directly (`wh-380-e-6-2020`, `wh-380-f-6-2020`); there is no need to ask Bedrock which blueprint it matches.

The disabled-blueprint check still runs on a text-match hit (`_outcome_from_text_match`), so a tenant that has disabled a form still gets `BLUEPRINT_DISABLED`.

### 2. Document-wide matching: any one page group matching, first form wins

`doc_lines` is a flat set of normalized lines from the entire document (typographic quotes converted to ASCII, internal whitespace collapsed). A page group matches if all its phrases appear anywhere in that set as whole lines. A revision matches if at least one page group matches. The first matching revision across the registry is returned.

**Why this is acceptable now:**

- Only two forms are registered (WH-380-E and WH-380-F). Both begin with `SECTION I - EMPLOYER`, and Parts A and B share headers, so those cannot identify a form on their own. Each registered group contains at least one phrase that is unique to its form: E's page 1 requires `SECTION II - HEALTH CARE PROVIDER` and `Employee's Serious Health Condition`, and its page 4 requires `PART C: Essential Job Functions`; F's page 1 requires `Family Member's Serious Health Condition` and `SECTION II - EMPLOYEE`, and its page 2 requires `SECTION III - HEALTH CARE PROVIDER`. This is a convention when writing specs; nothing enforces it at load time.
- pypdf does not guarantee page order in `extract_text()` output, so constraining a phrase to a specific page would require per-page extraction and page-number tracking. The current flat-set approach avoids that complexity.
- The `page` field on a `KeyPhraseGroup` is a **reporting label** (used to populate `missing_pages` in the response), not a location constraint. Phrases are matched against the full document regardless of which page they are declared on.

**Choosing phrases:** a phrase must read the same from pypdf and from Textract LINE blocks, because both feed the same matcher. Section headers do. A footer such as `Form WH-380-E, Revised June 2020 Page 1 of 4` does not: pypdf returns it as one line, Textract returns `Form WH-380-E, Revised June 2020` and `Page 1 of 4` as separate lines, so a complete scanned E reported `missingPages: [1]`. The E footer phrase, the F footer phrase (`...2020Page 1 of 4`, no space) and E's old page-2 group (`SECTION II - HEALTH CARE PROVIDER`, which is actually on page 1) were replaced or dropped for that reason.

**Revisit triggers:**

- A third form is added whose phrases overlap with an existing form's. At that point, per-page matching plus a minimum matched-group count is the fix, along with a load-time check that every group has a phrase unique to its form.
- An observed false positive in production logs.

### 3. Partial matches produce `missingPages` and response code 107

If at least one page group matches but not all, the match is still returned with `missing_pages` populated. The pipeline treats this as a partial upload: `_resolve_response_code` returns 107 ("Fewer pages than expected") for a successful extraction with missing pages, after the missing-required-fields and miscategorized checks.

The `page` number in `missing_pages` is the label from the spec, not a PDF page index. It is a human-readable indicator of which section of the form is absent. DynamoDB returns the stored numbers as `Decimal`, so the API response converts them to integers before serializing.

The admin viewer does not show the response code or missing pages yet.

### 4. Image-only PDFs are OCR'd at upload and the text layer embedded

pypdf cannot read an image-only PDF, so `convert_scanned_pdf` runs at upload, in `move_presigned_to_input` for presigned uploads and in `upload_document_for_processing` for direct uploads:

1. `_has_text_layer` checks the first `MAX_PAGES_PER_DOCUMENT` pages. If any page has text, the file is left alone.
2. Otherwise each page (up to `MAX_PAGES_PER_DOCUMENT`) is rendered to a JPEG whose long side is `SCANNED_PDF_OCR_MAX_IMAGE_PX` (2000), and sync Textract `DetectDocumentText` runs on all pages in parallel.
3. Each LINE is embedded as its own invisible text line (text rendering mode 3, one line per Textract LINE) in the PDF written to the input prefix, so pypdf splits them back into the same lines.
4. The original upload is kept in the preprocessing prefix; only the input copy has the text layer.

The size cap matters. A fixed 2x render scale produced ~18 MP PNGs near Textract's 10 MB limit for a phone-photo scan; capping the long side brought each page to ~0.5 MB.

**Failure behavior:** any error (a Textract failure on any page, a throttle, a missing IAM permission) returns the original bytes with a `WARNING`, and the document goes through Bedrock vision as before. One failed page drops the whole conversion. Partial results are not embedded, because a page with no lines would make its group look missing and yield a false 107.

**Requirements:** `textract:DetectDocumentText` on the presigned-processor and API roles.

**Cost and latency:** about 3-4s on a warm presigned-processor (render about 1s, parallel Textract about 2s, write about 0.4s), more on a cold start. This is paid by every image-only PDF, forms or not; a non-form scan then still goes to Bedrock. Total processing time now starts at the preprocessing write, so this time is counted (`s3PreprocessingWrittenAt`; `s3InputWrittenAt` is the input object's write time).

**Known gaps:**

- **Mixed PDFs.** A PDF with a digital cover sheet and scanned pages has a text layer on one page, so no conversion runs and text-match misses. It goes to Bedrock.
- **Per-page failure** falls back as described above rather than retrying.

### 5. Image uploads reuse the blur step's Textract output after the fact

For `image/*` uploads, the blur step already calls Textract. The pipeline uses a post-hoc retry after the parallel futures resolve:

1. `_get_blur_outcome` calls `get_words_and_lines` for image uploads (needed for blur detection). LINE blocks are carried in `_BlurOutcome.lines`.
2. `_run_preclassification` runs in parallel and calls `try_text_match_standard_form` without OCR lines - for images this returns `None` and falls through to Bedrock vision. Both Bedrock calls fire.
3. After both futures resolve, if `blur_outcome.lines` is non-empty and the vision outcome is still pending extraction (not a terminal rejection and not `BLUEPRINT_DISABLED`), the pipeline retries `try_text_match_standard_form` with `ocr_lines=blur_outcome.lines`. If that hits, the vision outcome is replaced with the text-match outcome.

**Resulting behavior for an image:**

| Vision outcome | Text-match hits | Result |
|---|---|---|
| Not a form, another blueprint, `other_document`, or an identity document | Yes | Text-match wins and the form goes to the form pipeline |
| Multiple documents on one page, or an inconsistent multipage | Yes | Vision's rejection stands (differs from PDFs, where those checks are skipped) |
| Blueprint disabled for the tenant | Yes | The disabled outcome stands |
| Any | Blur rejects it (blurry or no document) | The blur rejection wins |

**Cost:** zero additional Textract calls. No latency or Bedrock saving: both Bedrock calls have already started, and a hit does not shorten the wait. Token usage is recorded at each Bedrock call (`invoke_and_track`), so both calls still appear in `tokensByModel` and `estimatedCost` even though their vision result is replaced. (When this ADR was written, tokens were taken from the result and discarded with it, so these jobs showed `{}`.)

**Why LINE blocks, not WORD blocks:** key phrases are multi-word strings (e.g. `"SECTION II - HEALTH CARE PROVIDER"`). Individual WORD tokens can never match a multi-word phrase. Textract LINE blocks contain the full text of a printed line as a single string, which is the correct granularity for phrase matching.

### 6. Asymmetric cost of false positive vs. miss

A **false positive** routes a non-standard-form document into the Textract form pipeline. That pipeline expects a known field layout; a mismatch produces garbage extraction output and a failed or misleading result for the user.

A **miss** routes a standard form to Bedrock preclassification, which correctly identifies it and routes it to the form pipeline anyway. The only cost is the Bedrock latency and token spend.

This asymmetry is the primary argument for keeping phrase matching strict: phrases must be long enough and specific enough that they cannot plausibly appear in an unrelated document. The current phrases (`"Employee's Serious Health Condition"`, `"PART C: Essential Job Functions"`, `"SECTION II - HEALTH CARE PROVIDER"`) meet that bar. Shorter or more generic phrases (e.g. `"Section II"` alone) would not.

When adding phrases for a new form, the question to ask is: could this phrase appear in a document that is not this form? If yes, it is not a safe key phrase.

## Alternatives Considered

- **Run blur first for every image, then text-match.** Rejected: it would add the OCR time (~1.7s) to every non-form image, and most uploads are not forms.
- **Gate the image path on the declared document category.** Rejected: routing must not depend on user input.
- **Exit the image path early on a match without waiting for Bedrock.** Not built: it would save about 0.5s on form images only, and it saves no cost.
- **Convert images to PDFs with an embedded text layer at upload.** Rejected: it adds a Textract call per image that blur would duplicate, skips blur detection for converted images, and changes the stored content type.
- **Downscale the input copy before async Textract.** Tested and rejected: on the handwritten WH-380-E scan it saved about 1s per page on sync Textract, and below 2500 px long side it lost handwritten fields (30-32 of 35 fields matching versus 34 of 35 for the original).

## Consequences

### Positive

- Eliminates both Bedrock calls for WH-380-E and WH-380-F **PDF** uploads, with or without a text layer: the preclassification step falls from ~5-9s to about 0.3s for digital PDFs.
- Image-only PDFs reach the form pipeline without Bedrock, with the OCR cost moved to upload.
- Partial uploads are detected and reported with a specific response code rather than being silently misrouted.

### Negative

- The flat-set matching approach will not scale to forms with overlapping phrases. A third form that shares a phrase with an existing form requires a redesign to per-page matching with a minimum group count.
- Image-only PDFs pay OCR at upload whether or not they are forms, adding roughly 3-4s warm and a per-page Textract charge.
- Image uploads of standard forms still pay for both Bedrock calls, with no latency gain. The spend is recorded in `tokensByModel` and `estimatedCost`.
- A mixed text-and-scan PDF is not converted and misses the text match.
- One failed Textract page makes the whole upload-time conversion fall back to Bedrock.
- `missingPages` page numbers are spec labels, not PDF page indices. Callers that display them must treat them as opaque identifiers.
