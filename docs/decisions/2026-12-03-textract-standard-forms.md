# Use Textract AnalyzeDocument for Fixed-Layout Standard Forms Instead of BDA

- Status: accepted
- Date: 2026-12-03

## Context and Problem Statement

The platform uses Bedrock Data Automation (BDA) for document extraction across all document types. A subset of documents are fixed-layout government forms (e.g. WH-380-E, WH-380-F) where every field appears at a known position on the page with a printed label. Should these forms go through BDA like everything else, or should they use a dedicated extraction path?

## Decision Drivers

- Fixed-layout forms have deterministic structure: field labels are printed on the form itself, positions are stable across copies of a given revision (allowing for scan offset and scale), and the set of fields is fully known in advance.
- BDA is a general-purpose document intelligence service aimed at extracting fields from variable-layout documents where field positions are not known ahead of time.
- Fixed-layout government forms include checkboxes and radio groups. Per `forms/README.md`, Textract's selection elements mostly miss numbered radios and sometimes report the wrong status; radio detection requires pixel analysis of the rendered page.
- Fillable PDF versions of the same form exist alongside scanned/flat versions; both must produce the same output schema.

## Considered Options

- **BDA with a custom blueprint** - define a BDA blueprint for each form revision, route through the existing BDA pipeline.
- **Textract AnalyzeDocument (FORMS + TABLES) with a spec-driven mapper** - use Textract's key/value extraction on flat copies and AcroForm field reading on fillable PDFs, mapped to a schema defined in a `spec.yaml` per form revision.

## Decision Outcome

Chosen option: **Textract AnalyzeDocument with a spec-driven mapper**.

Fixed-layout forms are identified by preclassification: the classifier's blueprint match decides, and the user-provided category is only a fallback when the classifier produced no match. A matched form takes priority over every other extraction path. Machine-filled PDFs with AcroForm fields are read inline by the Document Processor. All other copies start an async Textract job, and its completion invokes the `form-result-processor` Lambda instead of the BDA result processor. The mapper reads field values from Textract key/value blocks (flat copies), falling back to the printed label's text line when Textract returns no key, or from AcroForm widgets (fillable PDFs), and maps them to a schema defined in `spec.yaml`. Radio groups are read by pixel analysis of the rendered page rather than Textract selection elements, which misses numbered radios and sometimes reports the wrong status.

### Positive Consequences

- Textract with a spec-driven mapper is better suited to fixed-layout forms: the mapper knows exactly which label corresponds to which field, on which page, in which position. BDA's general-purpose model has to infer this from the document itself.
- Radio groups are read by pixel analysis of the rendered page, because Textract selection elements mostly miss numbered radios and sometimes report the wrong status (per `forms/README.md`). Checkboxes use Textract selection elements or AcroForm widget states.
- Fillable and flat copies of the same form produce identical output schemas by construction, since both map to the same `spec.yaml`.
- Adding a new form or revision requires only a `spec.yaml` and a regenerated `forms_generated.json` - no BDA blueprint work and no AWS console steps. Both are checked into the repo, checked in CI, and ship with a normal release.
- The spec is human-readable and auditable: every field, its label, its page, and its format are explicit. A reviewer can verify the mapping against the printed form without running any code.
- Per-revision detection: the form's printed footer is matched against the uploaded document to identify the exact revision, so the matching field mapping is selected when multiple revisions of the same form are in circulation.

### Negative Consequences

- A new extraction path adds pipeline complexity: a separate Lambda (`form-result-processor`), a separate trigger (SNS from Textract's async job completion, not used for fillable PDFs read inline), and a separate spec format to maintain.
- Each form revision requires a hand-checked `spec.yaml`. The generator (`form generate-draft-spec`) saves the initial typing but a person must verify every field label, type, and format against the actual form.
- Label matching depends on the text Textract returns: the label in the spec is compared after normalization (case, punctuation, and whitespace are ignored), but an OCR misreading of a word will not match, and what Textract returns can differ from what is printed. Labels must be validated against real Textract output, not just the printed form.
- Radio group detection uses pixel analysis of the rendered PDF page, which requires the uploaded file to be available at result-processing time and adds a rendering step. When the page cannot be read (for example, image uploads) or no circle is found for an option, that option falls back to Textract's selection status.
- The path only applies to forms registered in `definitions/`. A form that is not registered falls through to BDA.

## Pros and Cons of the Options

### Textract AnalyzeDocument with spec-driven mapper (chosen)

- Good, because field mapping is deterministic and fully auditable from the spec.
- Good, because radio groups are read from the rendered page, since Textract selection elements mostly miss numbered radios.
- Good, because fillable and flat copies produce the same schema without post-processing.
- Good, because adding a new form requires no blueprint work or AWS console steps, only a spec and a normal release.
- Good, because per-revision detection selects the matching mapping for each recognized revision.
- Bad, because it adds a separate Lambda, trigger, and spec format to maintain.
- Bad, because spec labels must be validated against real Textract output, not just the printed form.

### BDA with a custom blueprint

- Good, because it reuses the existing extraction pipeline with no new Lambda or trigger.
- Good, because blueprint definitions are already the standard pattern for other document types.
- Bad, because fillable and flat copies would likely need separate blueprints or normalization logic to produce the same schema.
- Bad, because BDA is a general-purpose model, whereas Textract with a spec-driven mapper is better suited to fixed-layout forms where field positions are known in advance.

## Links

- Form spec format and developer CLI: [forms/README.md](../../documentai-api/src/documentai_api/forms/README.md)
- Form definitions: [forms/definitions/](../../documentai-api/src/documentai_api/forms/definitions/)
- Result processor: [jobs/form_result_processor/](../../documentai-api/src/documentai_api/jobs/form_result_processor/)
- Routing: [pipeline/document_lifecycle.py](../../documentai-api/src/documentai_api/pipeline/document_lifecycle.py) (`_detect_standard_form`)
- Related: [ADR-2026-12-04](2026-12-04-text-match-preclassification.md) - text-match preclassification that identifies standard forms before Bedrock runs
