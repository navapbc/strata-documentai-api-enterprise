# Standard forms

How to define a fixed-layout form (e.g. a state benefits application). Fix-layout forms are read and mapped to one schema, separate from, and instead of extracting with a BDA blueprint:

- **Fillable PDFs** are read from their AcroForm fields with pypdf.
- **Flat PDFs and scans** are read with Textract `AnalyzeDocument` (`FORMS`), matching key/value labels.

`definitions/wh-380-e/` and `definitions/wh-380-f/` are working references.

## Layout

```
definitions/
  <form_slug>/
    <revision>/
      config.toml         # form and revision settings; the generator's input
      blank.pdf           # a blank copy of the form
      textract.json.gz    # Textract snapshot of the blank (flat forms only)
      spec.yaml           # the form's definition: generated, then checked by hand
```

The registry walks the forms directory and loads every `spec.yaml` it finds, wherever it sits. Each one is a single revision and lists every field it maps; there is no base file and no inheritance. Revisions with the same `form_slug` are grouped into one form, which is how an uploaded document's revision is detected from its footer.

## File format

`meta` identifies the form and the revision:

```yaml
meta:
  form_slug: form-123               # the form family; shared by all of its revisions
  form_name: Form 123               # display name
  revision: "11/26"
  document_type: form-123-11-26     # unique per revision: the key used for blueprint matching
  title: Example Form Title
  footer: FRM-123 11/26             # printed footer; how an uploaded document's revision is detected
  footer_position: bottom           # required when footer is set: "top" or "bottom"; which edge of each page to search
```

Every other top-level key is one field, keyed by its schema path. A generated entry looks like this:

```yaml
page_3.supplemental_security_income_ssi:
  page: 3
  label: Supplemental Security Income (SSI)
  type: checkbox                                # text | checkbox | radio
  required: false                               # set to true by hand where the form requires an answer
  validated: false                              # set to true once checked against the form
  acroform: Supplemental Security Income SSI    # PDF AcroForm field name, for fillable forms
  acroform_values:
    "true": /On                                 # output value -> widget state
```

Entries for flat forms have the same keys without the `acroform` ones. The engine reads these optional keys as well, which you add by hand:

```yaml
tell-us-about-you.name:                         # section.field
  format: ssn                                   # ssn | phone | date | sex
  textract: "Name (Include first, ...):"        # label text Textract reads on a flat copy

people-in-your-home.person_identity.0.name:     # section.table.index.field (repeating)
  ...
people-in-your-home.person_demographics.0.sex:
  acroform: Person 1 Sex
  acroform_values:
    /0: M                                       # radio/checkbox state -> output value
    /1: F
```

- `acroform_values` maps raw states to output values. With no `acroform` key, each key is the name of a separate named-button PDF field (checkbox groups whose field name is the value).
- A path with an index component (`.0.`) belongs to a repeating table. Repeating tables are emitted as lists, and the index is the row.
- A field may have only `acroform`, only `textract`, or both. Add `textract` to everything you want read from flat copies.
- `required` and `validated` are for the people checking the spec. The engine does not read them yet.
- `generated` is written only on entries that need a look: `auto:review` (the label was guessed) or `conflict:duplicate` (the path clashes with another). Set it to `manual` when you change a label.

## Field types and formats

`type` says how the answer is marked on the page, which decides how a flat copy is read:

- `text` (default): a Textract key/value pair whose value is the text.
- `checkbox`: a Textract selection element; `SELECTED` becomes `true` and `NOT_SELECTED` becomes `false`.
- `radio`: an answer chosen from several options, read from flat copies as described below.

Fillable PDFs are read through `acroform` regardless of `type`.

`format` says what the value means and normalizes it the same way for fillable and flat copies (`utils/normalizers.py`):

| format  | output                  |
| ------- | ----------------------- |
| `ssn`   | 9 digits                |
| `phone` | 10 digits               |
| `date`  | ISO 8601 (`YYYY-MM-DD`) |
| `sex`   | `M` or `F`              |

A value that doesn't fit its format is kept as read and given a lower confidence score, so it can be reviewed.

## How Textract labels are matched

Labels are compared ignoring case and whitespace. An exact match (punctuation included) is used if the form has one, otherwise punctuation is ignored, so `Other` (a checkbox) is not confused with `Other:` (a text field). When several paths share one label (one per person, one per row), the occurrences on the page are assigned to the paths in index order, **top to bottom** (Textract returns fields out of reading order, so they are sorted by position first). Two consequences:

- A blank row that Textract emits no key for shifts later rows up by one.
- Rows only line up if every repeated block on the form uses the same label text.

Use the label text Textract actually returns, not the text printed on the form; check it against real blocks.

## Radio groups

A `type = "radio"` field lists its options by the text printed beside each circle, and its `textract` label is the question text, which locates the group:

```yaml
people-in-your-home.person_school.0.in_school:
  type: radio
  acroform: Person 1 Are you in school?
  acroform_values:
    /0: "true"                                        # /0 is the first circle printed, "Yes"
    /1: "false"
  textract: Are you in school?                        # question text (a plain line, not a key/value)
  options:
    - value: "true"
      label: Yes
    - value: "false"
      label: No
```

Each option is the occurrence of its label that best matches where the options sit:

- `options_placement` says where the options are relative to the question text: `after` (the same line after it, or the line a long list wraps to), `above` or `below`. Set a default in `[meta]` and override it per field.
- `circle_position` says where the circle is relative to its option text: `before` (default, reading order, like `○ Yes`), `after`, `above` or `below`.

Everything is sized from the text's own height, never from page fractions, so a form that is zoomed in or out, or shifted, on the page reads the same way.

The mark is read from the rendered page: the circle is found at the `circle_position` of the option text (the nearest roughly circular blob of about the text's height) and its dark-pixel density decides. An option counts as marked when it is clearly darker than the lightest circle in its group, so a thin X and a filled dot both read as marked. There are no positions or sizes to calibrate. Textract is not used for this because it mostly misses numbered radios and sometimes reports the wrong status. It needs the uploaded PDF, so for image uploads, or when no circle is found for an option, Textract's `SELECTED` / `NOT_SELECTED` status is used instead.

If more than one option reads as marked, the darkest wins and the value gets a lower confidence score. If no circle is found for an option, it is skipped. State numbers (`/0`, `/1`) follow the order the circles are printed left to right, so check which option each one is before mapping it.

## Developer CLI (`form`)

All standard form tooling is under the `form` entry point:

| Command | What it does |
|---|---|
| `form generate-draft-spec <blank.pdf>` | Generate a draft `spec.yaml` from AcroForm widgets or a Textract snapshot |
| `form generate-textract-snapshot <blank.pdf>` | Run Textract on a blank flat PDF and save `textract.json.gz` next to it |
| `form preview-spec <slug>` | Print the API response shape a spec would produce, by page |
| `form generate-blueprint-schema <slug>` | Print the blueprint-style JSON schema for registering a form type |
| `form dump-acroform-fields <slug>` | Print extracted AcroForm sections for each fillable PDF fixture |

Run `uv run form <command> --help` for options.

## Generating a spec

`form generate-draft-spec` writes a draft `spec.yaml` next to `config.toml`. A person checks it against the form and fixes it by hand; the generator only saves the typing.

```toml
# config.toml
form_slug = "form-123"
form_name = "Form 123"
revision = "8/24"
title = "Example Application for Benefits (Form 123)"
document_type = "form-123-8-24"
footer = "Form 123 8/24"
footer_position = "bottom"
skip_pages = ["1-2", "4"]          # pages to leave out
```

- **Fillable PDFs:** the generator reads the AcroForm widgets (names, kinds, radio groups with their options) and labels each from its tooltip, the printed text beside it, or its field name. No Textract is needed.
- **Flat PDFs:** save a Textract snapshot of the blank once, then generate from it:

    ```bash
    uv run form generate-textract-snapshot path/to/blank.pdf
    uv run --extra cli-textract form generate-draft-spec path/to/blank.pdf
    ```

    The snapshot step calls Textract (`FORMS`, `TABLES`, `LAYOUT`) on the pages that are not skipped and writes `textract.json.gz`; the generator needs the `cli-textract` extra.

- The generator will not overwrite an existing `spec.yaml`. Delete it to regenerate.

## Checking a spec

Every field starts with `validated = false`, and some carry `generated = "auto:review"` or `"conflict:duplicate"`. For each one:

1. Confirm it against the form: the label, the type, the options of a radio, and that it is a real field.
2. Set `required = true` where the form requires an answer.
3. Set `generated = "manual"` if you changed a label, and `validated = true` once it is right.
4. Fix `auto:review` entries (the label was a guess from the field name or a printout) and `conflict:duplicate` paths.
5. Add anything the generator missed. Printed boxes can be counted per page to find a gap.

Entries are keyed by `page_<n>.<label>` until you give them a section: rename the paths to group fields (`person_1.name`) and index repeating rows (`.0.`, `.1.`).

## Adding a form or revision

1. Put `blank.pdf` and a `config.toml` in `<form_slug>/<revision>/`. Use the same `form_slug` as the other revisions of the form, and a unique `document_type`.
2. Generate and check the spec as above.
3. For a new revision of an existing form, compare it with the previous revision's `spec.yaml` and carry over the paths and labels that did not change.
4. Validate against filled-in copies of both kinds (fillable and flat), not just the blank form.
