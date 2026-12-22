# BDA vs Textract: Standard Forms Benchmark

Compares Bedrock Data Automation (BDA), using a custom blueprint, with the Textract spec-driven
mapper on the WH-380-E and WH-380-F flat fixtures. The results support
[ADR-2026-12-03](../../decisions/2026-12-03-textract-standard-forms.md).

## Results

Run `20261222T152211Z` covered 9 fixtures, 36 pages and 228 expected fields. BDA selected the
correct blueprint for every fixture.

### Takeaways

- **Latency is the deciding factor:** BDA took 38-54s per 4-page form, compared with 10-14s for
  the asynchronous Textract job.
- Fillable PDF copies require no AWS service call on the Textract path, as their AcroForm
  fields are read inline. Routing them to BDA would add a ~45s job to each one.
- On printed copies, accuracy is comparable, and BDA is about 20% cheaper per page.

### Speed and cost

| | Textract path | BDA |
|---|---|---|
| Latency per flat document | 🟢 10-14s (from end-to-end runs) | 🟡 43.9s average |
| Fillable copies | 🟢 Read inline, no service call | 🟡 One BDA job per copy |
| Cost (36 pages) | 🟡 $1.80 | 🟢 $1.44 |

### Accuracy

Match counts exact and approximate values; Exact counts exact values only. See
[Method](#method) for how values are graded.

| | Textract path | BDA |
|---|---|---|
| Match: printed (194) / handwritten (34) | 🟢 100% / 100% | 🟡 99.5% / 94.1% |
| Exact: printed / handwritten | 🟢 100% / 97.1% | 🟡 99.5% / 85.3% |
| Match: text / checkbox / radio | 🟢 100% / 100% / 100% | 🟡 98.5% / 100% / 98.6% |
| Extras (values in blank fields) | 🟢 1 | 🟡 2 |

### By document

| Document | Pages | Fields | Textract Match | BDA Match | Match Delta | Textract Extras | BDA Extras | Textract Cost | BDA Cost | BDA Duration |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| WH-380-E full | 4 | 57 | 100.0% | 100.0% | 0% | 0 | 0 | $0.20 | $0.16 | 44.9s |
| WH-380-E first-options | 4 | 17 | 100.0% | 100.0% | 0% | 0 | 1 | $0.20 | $0.16 | 41.5s |
| WH-380-E last-options | 4 | 18 | 100.0% | 100.0% | 0% | 0 | 0 | $0.20 | $0.16 | 38.5s |
| WH-380-E sparse | 4 | 5 | 100.0% | 100.0% | 0% | 0 | 0 | $0.20 | $0.16 | 38.2s |
| WH-380-E handwritten | 4 | 34 | 100.0% | 94.1% | -5.9% | 1 | 0 | $0.20 | $0.16 | 44.8s |
| WH-380-F full | 4 | 63 | 100.0% | 100.0% | 0% | 0 | 0 | $0.20 | $0.16 | 47.5s |
| WH-380-F first-options | 4 | 15 | 100.0% | 93.3% | -6.7% | 0 | 1 | $0.20 | $0.16 | 44.5s |
| WH-380-F last-options | 4 | 15 | 100.0% | 100.0% | 0% | 0 | 0 | $0.20 | $0.16 | 53.8s |
| WH-380-F sparse | 4 | 4 | 100.0% | 100.0% | 0% | 0 | 0 | $0.20 | $0.16 | 41.4s |

### By field

Fields that either path did not extract exactly: ✅ exact, 🟡 approximate, ❌ incorrect or
missing. Provider signatures are not scored, as the expected files do not record a value for
a drawn signature.

| Document | Field | Expected | Textract | BDA |
| --- | --- | --- | --- | --- |
| WH-380-E first-options | `incapacity_plus_treatment` | (blank) | ✅ (blank) | ❌ true |
| WH-380-E handwritten | `seen_dates_line_2` | (blank) | ❌ has not) also resulted in a course of continuing treatment under the supervision of a | ✅ (blank) |
| WH-380-E handwritten | `job_title` | Haberdasher | ✅ Haberdasher | 🟡 Haber dasher |
| WH-380-E handwritten | `regular_work_schedule` | MONDAY - FRIDAY 9AM - 12PM | ✅ MONDAY - FRIDAY 9AM - 12PM | 🟡 MONDAY-FRIDAY 9AM- 12PM |
| WH-380-E handwritten | `email` | N/A | ✅ N/A | ❌ (blank) |
| WH-380-E handwritten | `fax` | N/A | ✅ N/A | ❌ (blank) |
| WH-380-E handwritten | `provider_business_address` | Massachusetts General Hospital, 55 FRUIT ST. BOSTON, MA 02114 | 🟡 Massachuset General Hospital, 55 FRUIT ST. BOSTON, 02114 MA | 🟡 Massachuse General Hospital, 55 FRUIT ST. 02114 TON, MA |
| WH-380-F first-options | `incapacity_plus_treatment` | (blank) | ✅ (blank) | ❌ true |
| WH-380-F first-options | `inpatient_care_tense` | has_been | ✅ has_been | ❌ (blank) |

## Method

- **Textract** is replayed offline from the recorded `.textract.json.gz` snapshots through
  `match_form_output`, with the source PDF supplied so radio groups are read by pixel density,
  as in production. The golden tests require the mapper to match these same expected files, so
  the Textract results confirm the mapper is correct on these fixtures rather than serving as an
  independent measurement.
- **BDA** runs live against one blueprint and one project per form, both generated from the
  same `spec.yaml` and named with a hash of the schema. Field instructions specify the values
  the extractors emit (for example `has_been`, `true` and ISO dates), and BDA output passes
  through the same date and phone normalizers as the Textract path.
- **Fixtures** are the nine flat copies. Fillable copies are excluded as they never reach
  Textract.
- **Scoring** compares each value with what is written on the page (the first value in
  expected.json). A text value is exact when it matches after normalization (case, currency
  symbols, commas and date format are ignored) and approximate when it is at least 80% similar.
  Checkbox and radio values are either exact or incorrect. Extras are values returned for fields
  that expected.json omits, which are blank or unmarked on the page.
- **Cost** uses the rates in `config/model_cost.json`: $0.05 per page for Textract FORMS and
  $0.04 per page for BDA custom output. BDA duration is wall-clock time from invocation to
  completion.

## Running

From `documentai-api/`, score Textract only, with no AWS calls:

```bash
uv run ../docs/documentai-api/bda-standard-forms-benchmark/run_benchmark.py --skip-bda
```

Run BDA live:

```bash
uv run ../docs/documentai-api/bda-standard-forms-benchmark/run_benchmark.py --bucket <input bucket> --profile-arn <BDA_PROFILE_ARN> --aws-profile <profile>
```

Reprint the tables from `results.json`, or re-score it from its stored values after a scoring
change:

```bash
uv run ../docs/documentai-api/bda-standard-forms-benchmark/run_benchmark.py --table
```

```bash
uv run ../docs/documentai-api/bda-standard-forms-benchmark/run_benchmark.py --regrade
```

A live run writes inputs and outputs under `s3://<bucket>/benchmark/bda/<run id>/`, a prefix no
dev pipeline trigger watches, and records blueprint names rather than ARNs. It requires the
Bedrock Data Automation blueprint, project and invocation permissions, plus `s3:PutObject` and
`s3:GetObject` on the bucket.

### Cleanup

```bash
uv run ../docs/documentai-api/bda-standard-forms-benchmark/run_benchmark.py --cleanup --bucket <input bucket> --aws-profile <profile>
```

Lists every object under `s3://<bucket>/benchmark/bda/` (uploads and BDA output) and every
`benchmark-*` project and blueprint, then deletes them only after a `y` at the prompt.
`results.json` is kept.
