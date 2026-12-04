# Text-match preclassification for standard forms

- Status: accepted
- Date: 2026-12-04

Technical Story: WH-380-E and WH-380-F digital PDF uploads were paying a ~5.5s Bedrock classification call that could be skipped entirely - the forms carry unique printed phrases that identify them without vision.

## Context and Problem Statement

Before sending a document to Bedrock for preclassification, we can attempt a cheap text-only match against the standard form registry. Each form revision declares `key_phrases`: groups of phrases, one group per significant page, that must all appear together to identify that revision. For digital PDFs, pypdf extracts the embedded text layer at near-zero cost. For scanned images, Textract LINE blocks from the blur-detection step are reused.

If a match is found, both the Bedrock preclassification call and the blueprint-matching call are skipped entirely and the document is routed directly to the standard-form pipeline.

## Decision Drivers

- Bedrock preclassification adds ~5.5s of latency and ~$0.001–0.003 per document; standard forms are a high-volume path
- The forms carry printed phrases that are unique enough to identify them without vision
- A false positive (non-form routed to the form pipeline) is more harmful than a miss (form falls through to Bedrock)
- The scanned image path must not add a new Textract call

## Decisions

### 1. Skip all Bedrock calls on a text-match hit

When `try_text_match_standard_form` returns a match, `_run_preclassification` returns immediately without calling Bedrock at all - neither preclassification nor blueprint matching. This means the following checks are not performed:

- **Multi-document detection** (`max_document_count_on_page > 1`): not applicable - a text match confirms the document is a known single form, not a bundle.
- **Multipage inconsistency** (`has_multipage_inconsistency`): not applicable - the phrases span the whole document; a match already implies the pages are consistent.
- **Category mismatch** (`category_match`): text evidence beats the user-supplied category. If the phrases match WH-380-E, the document is WH-380-E regardless of what the user declared.
- **Blueprint matching**: also skipped. The text match identifies the form revision directly (`wh-380-e-6-2020`, `wh-380-f-6-2020`); there is no need to ask Bedrock which blueprint it matches.

### 2. Document-wide matching: any one page group matching, first form wins

`doc_lines` is a flat set of normalized lines from the entire document. A page group matches if all its phrases appear anywhere in that set. A revision matches if at least one page group matches. The first matching revision across the registry is returned.

**Why this is acceptable now:**

- Only two forms are registered (WH-380-E and WH-380-F). Their page-1 phrases are distinct: WH-380-E uses `"Employee's Serious Health Condition"` and WH-380-F uses `"Family Member's Serious Health Condition"` and `"SECTION II - EMPLOYEE"`. There is no overlap that could produce a false positive between the two.
- pypdf does not guarantee page order in `extract_text()` output, so constraining a phrase to a specific page would require per-page extraction and page-number tracking. The current flat-set approach avoids that complexity.
- The `page` field on a `KeyPhraseGroup` is a **reporting label** (used to populate `missing_pages` in the response), not a location constraint. Phrases are matched against the full document regardless of which page they are declared on.

**Revisit triggers:**

- A third form is added whose page-1 phrases overlap with an existing form's phrases. At that point, per-page matching plus a minimum matched-group count is the fix.
- An observed false positive in production logs.

### 3. Partial matches produce `missing_pages` and response code 107

If at least one page group matches but not all, the match is still returned with `missing_pages` populated. The pipeline treats this as a partial upload and returns response code 107 ("Fewer pages than expected") rather than routing to Bedrock.

The `page` number in `missing_pages` is the label from the spec, not a PDF page index. It is a human-readable indicator of which section of the form is absent, not a byte offset.

### 4. Scanned image fallback reuses the blur step's Textract output

For scanned images (`image/*`), pypdf is not called and `doc_lines` is empty after the PDF path. Rather than making a new Textract call, the pipeline uses a post-hoc retry after the parallel futures resolve:

1. `_get_blur_outcome` calls `get_words_and_lines` for all image uploads (needed for blur detection). LINE blocks are carried in `_BlurOutcome.lines`.
2. `_run_preclassification` runs in parallel and calls `try_text_match_standard_form` without OCR lines - for images this always returns `None` and falls through to Bedrock vision.
3. After both futures resolve, if `blur_outcome.lines` is non-empty and preclassification went through vision (returned a pending status, not a terminal rejection), the pipeline retries `try_text_match_standard_form` with `ocr_lines=blur_outcome.lines`. If that hits, the Bedrock result is discarded and replaced with the text-match outcome.

**Cost:** zero additional Textract calls. The blur step runs for all image uploads regardless; the LINE blocks are a free byproduct of the WORD blocks already fetched.

**Scanned PDFs are not covered.** `_get_blur_outcome` only fetches Textract lines for `image/*` content types; blur detection skips PDFs entirely. A scanned PDF (image-only, no embedded text layer) will not have OCR lines available and will always go through Bedrock vision. Covering scanned PDFs would require a separate Textract call in the preclassification path, which adds cost and latency.

**Why LINE blocks, not WORD blocks:** key phrases are multi-word strings (e.g. `"SECTION II - HEALTH CARE PROVIDER"`). Individual WORD tokens can never match a multi-word phrase. Textract LINE blocks contain the full text of a printed line as a single string, which is the correct granularity for phrase matching.

**WH-380-F no-space phrase removed.** The spec previously included `"Form WH-380-F, Revised June 2020Page 1 of 4"` in the page-1 group - a phrase where pypdf joins two printed regions without a separator. Textract returns those two parts as separate LINE blocks, so the phrase could never match via the OCR path. It was removed from the spec; the remaining page-1 phrases (`"Family Member's Serious Health Condition"` and `"SECTION II - EMPLOYEE"`) are sufficient and unique. The WH-380-E equivalent (`"Form WH-380-E, Revised June 2020 Page 1 of 4"`) has a space but fails the same way: Textract also returns `Form WH-380-E, Revised June 2020` and `Page 1 of 4` as separate lines, so a complete scanned E reported `missingPages: [1]`. It was replaced by the section headers `"SECTION I - EMPLOYER"` and `"SECTION II - HEALTH CARE PROVIDER"`, which Textract and pypdf return identically. The old page-2 group `"SECTION II - HEALTH CARE PROVIDER"` was dropped because that header is on page 1.

### 5. Asymmetric cost of false positive vs. miss

A **false positive** routes a non-standard-form document into the Textract form pipeline. That pipeline expects a known field layout; a mismatch produces garbage extraction output and a failed or misleading result for the user.

A **miss** routes a standard form to Bedrock preclassification, which correctly identifies it and routes it to the form pipeline anyway. The only cost is the Bedrock latency and token spend.

This asymmetry is the primary argument for keeping phrase matching strict: phrases must be long enough and specific enough that they cannot plausibly appear in an unrelated document. The current phrases (`"Employee's Serious Health Condition"`, `"PART C: Essential Job Functions"`, `"SECTION II - HEALTH CARE PROVIDER"`) meet that bar. Shorter or more generic phrases (e.g. `"Section II"` alone) would not.

When adding phrases for a new form, the question to ask is: could this phrase appear in a document that is not this form? If yes, it is not a safe key phrase.

## Consequences

### Positive

- Eliminates both Bedrock calls (preclassification and blueprint matching) for WH-380-E and WH-380-F **digital PDF** uploads: ~5.5s latency saving and ~$0.001–0.003 per document.
- No new AWS service calls for scanned images; Textract is already called for blur detection.
- Partial uploads are detected and reported with a specific response code rather than being silently misrouted.

### Negative

- The flat-set matching approach will not scale to forms with overlapping phrases. A third form that shares a phrase with an existing form requires a redesign to per-page matching with a minimum group count.
- Scanned PDFs are not covered by the OCR fallback. Only `image/*` uploads get Textract lines from the blur step; a scanned PDF always goes through Bedrock vision.
- For scanned images, preclassification and blur run in parallel, so both Bedrock calls (preclassification and blueprint matching) have already fired by the time the OCR retry resolves. The retry gives correct routing but does not save latency or cost for image uploads.
- `missing_pages` page numbers are spec labels, not PDF page indices. Callers that display them must treat them as opaque identifiers, not as zero- or one-based page offsets into the uploaded file.
