# Standard forms

How to define a fixed-layout form (e.g. a state benefits application). Fixed-layout forms are read and mapped to one schema, separate from, and instead of extracting with a BDA blueprint:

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
      textract.json.gz    # Textract snapshot of the blank (flat-only forms)
      spec.yaml           # the form's definition: generated, then checked by hand
```

The registry walks `definitions/` and loads every `spec.yaml` it finds, wherever it sits. Each one is a single revision and lists every field it maps; there is no base file and no inheritance. Revisions with the same `form_slug` are grouped into one form, which is how an uploaded document's revision is detected from its footer.

`forms_generated.json` (under `generated/`) is built from the specs by `make pull-forms`. CI runs `make check-forms` and fails if a spec changed without it being regenerated.

## File format

A spec has two top-level keys: `meta`, and `sections`.

`meta` identifies the form and the revision:

```yaml
meta:
  form_slug: "form-123"             # the form family; shared by all of its revisions
  form_name: "Form 123"             # display name
  revision: "11/26"
  document_type: "form-123-11-26"   # unique per revision: the key used for blueprint matching
  title: "Example Form Title"
  footer: "FRM-123 11/26"           # printed footer; how an uploaded document's revision is detected
  footer_position: "bottom"         # required when footer is set: "top" or "bottom"
  textract_features: ["FORMS"]      # FORMS | LAYOUT | TABLES; defaults to FORMS and TABLES
```

`form_slug` and `revision` are required. `meta` may also set `value_placement`, `options_placement` and `circle_position` as defaults for every field.

`sections` holds the fields, grouped by where they sit on the form. Each section has a `page` and a `fields` mapping; every field is an inline mapping with a `label` and a `description`:

```yaml
sections:
  section_i_employer:
    page: 1
    fields:
      employee_first_name:
        label: "First"
        description: "Employee first name"
        acroform: "Employee name First"
      date_certification_requested:
        label: "Date"
        description: "Date certification was requested"
        format: date
        value_placement: after
        acroform: "Date"
```

A field's schema path is `<section>.<field>`; groups and repeating rows add levels (`section.group.field`, `section.table.0.field`). All of it is returned by the API under that path.

### Field keys

| Key | Meaning |
|---|---|
| `label` | The text printed on the form. Flat copies are matched against it. Must be double-quoted, with no leading or trailing space. |
| `description` | **Required.** What the answer means, in plain language. The API and the blueprint schema return it. |
| `type` | `text` (default), `checkbox` or `radio`: how the answer is marked on the page. |
| `format` | `ssn`, `phone`, `date`, `sex`, `money` or `row_number`: normalizes the value (see below). |
| `page` | The printed page. Inherited from the section; set it to override. |
| `acroform` | The PDF AcroForm field name, for fillable copies. |
| `acroform_values` | Maps raw widget states to output values (see below). |
| `options` | Radio only: the answers, each `{ value, label }`. |
| `options_placement`, `circle_position` | Radio only: how to find the marks (see Radio groups). |
| `value_placement` | `before`, `after`, `above` or `below`: where the value sits relative to its label, when Textract pairs the key with no value. |
| `text_fragment_after`, `text_fragment_above`, `text_fragment_below` | Printed text that bounds the value for an `after` or `below` placement, so the wrong line is not picked up. |
| `text_fragment_after: "EOL"` | The value runs to the end of its row, with no printed text after it. If nothing is on the row after the label, the field is empty. |

`required` and `validated` are accepted on sections and fields for the people checking the spec. The engine does not read them.

The loader rejects a field with no `description`, and a bare `name: "Label"` string is not a field: every field is an inline mapping.

- **Copy `acroform` names exactly.** PDF field names can contain typographic characters, such as a curly apostrophe (`’`), and a straight one will not match. `uv run form dump-acroform-fields <slug>` prints the names as the PDF has them.
- `acroform_values` maps raw states to output values. With no `acroform` key, each key is the name of a separate named-button PDF field (checkbox groups whose field name is the value).

### Grouping fields

A field name can hold a `fields` table, which makes it a group:

```yaml
      language:
        type: checkbox_group          # every field in the group is a checkbox
        fields:
          english: { label: "English", description: "Speaks English" }
          spanish: { label: "Spanish", description: "Speaks Spanish" }
```

- **Yes/no pairs.** `type: checkbox_yes_no` on a field expands to `<name>.yes_checkbox` and `<name>.no_checkbox`. The pair shares the field's `description`; add a `yes:` or `no:` table to override a key (for example `acroform`) on one of them. The question goes in `label` and is kept as the pair's `group_label`.
- **Follow-ups.** `_if_yes` and `_if_no` on a yes/no field add fields to the pair's group, each with its own `label` and `description`.
- **Repeating rows.** `repeat: N` on a group makes N rows (`section.table.0.field`, `.1.`, ...). `pages: [1, 2, 2]` gives each row's page, `arrange: across | down` says which way side-by-side rows read, `row_numbers: true` drops printed row numbers, and `_remove_if_missing_key: <field>` removes rows whose value for that field is missing. A repeat sits directly in a section, or in another repeat for a nested table. Use `{n}` (and `{m}` for a nested repeat) in an `acroform` name for the row number.
- **Named rows.** `each: ["rent", "water"]` copies a group once per name (`section.rent.field`); `{name}` in an `acroform` name is the row name. Written as a map, `each: { rent: "Rent", water: "Water" }`, the values are the row labels printed on the form, and each row's fields are read from the line with that label.

## Field types and formats

`type` says how the answer is marked on the page, which decides how a flat copy is read:

- `text` (default): a Textract key/value pair whose value is the text.
- `checkbox`: a Textract selection element; `SELECTED` becomes `true` and `NOT_SELECTED` becomes `false`.
- `radio`: an answer chosen from several options, read from flat copies as described below.

Fillable PDFs are read through `acroform` regardless of `type`.

`format` says what the value means and normalizes it the same way for fillable and flat copies (`utils/normalizers.py`):

| format       | output                                                    |
| ------------ | --------------------------------------------------------- |
| `ssn`        | 9 digits                                                  |
| `phone`      | 10 digits                                                 |
| `date`       | ISO 8601 (`YYYY-MM-DD`)                                   |
| `sex`        | `M` or `F`                                                |
| `money`      | a plain number: `$ 2,000` becomes `2000`                  |
| `row_number` | the text with a leading printed row number (`1.`) removed |

A value that doesn't fit its format is kept as read and given a lower confidence score, so it can be reviewed.

## How Textract labels are matched

For flat copies, a field is found by its `label`. Labels are compared ignoring case and whitespace. An exact match (punctuation included) is used if the form has one, otherwise punctuation is ignored, so `Other` (a checkbox) is not confused with `Other:` (a text field). When several paths share one label (one per person, one per row), the occurrences on the page are assigned to the paths in index order, **top to bottom** (Textract returns fields out of reading order, so they are sorted by position first). Two consequences:

- A blank row that Textract emits no key for shifts later rows up by one.
- Rows only line up if every repeated block on the form uses the same label text.

Use the label text Textract actually returns, not the text printed on the form; check it against real blocks.

## Radio groups

A `type: radio` field lists its options by the text printed beside each circle, and its `label` is the question text, which locates the group:

```yaml
      job_description_attached:
        label: "Job description"
        description: "Whether job description is attached"
        type: radio
        options: [{ value: "attached", label: "is" }, { value: "not_attached", label: "is not attached" }]
        acroform: "Job description"
        acroform_values: { "/is": "attached", "/is not attached": "not_attached" }
```

Each option is the occurrence of its label that best matches where the options sit:

- `options_placement` says where the options are relative to the question text: `after` (the same line after it, or the line a long list wraps to), `above` or `below`. Set a default in `meta` and override it per field.
- `circle_position` says where the circle is relative to its option text: `before` (default, reading order, like `○ Yes`), `after`, `above` or `below`.

Everything is sized from the text's own height, never from page fractions, so a form that is zoomed in or out, or shifted, on the page reads the same way.

The mark is read from the rendered page: the circle is found at the `circle_position` of the option text (the nearest roughly circular blob of about the text's height) and its dark-pixel density decides. An option counts as marked when it is clearly darker than the lightest circle in its group, so a thin X and a filled dot both read as marked. There are no positions or sizes to calibrate. Textract is not used for this because it mostly misses numbered radios and sometimes reports the wrong status. It needs the uploaded PDF, so for image uploads, or when no circle is found for an option, Textract's `SELECTED` / `NOT_SELECTED` status is used instead.

If more than one option reads as marked, the darkest wins and the value gets a lower confidence score. If no circle is found for an option, its Textract selection status is used instead. For fillable PDFs, the widget states (`/0`, `/1`, or the option text) follow the order the circles are printed, so check which option each one is before mapping it.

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

- Every generated field gets a `description` that is a copy of its `label`. The loader accepts it, but replace each one with what the answer means.
- The generator will not overwrite an existing `spec.yaml`. Delete it to regenerate.

## Checking a spec

The generator puts fields in sections named `page_<n>`. For each field:

1. Confirm it against the form: the label, the type, the options of a radio, the `acroform` name, and that it is a real field.
2. Replace the copied `description` with a plain-language one.
3. Fix labels the generator guessed from a field name or a printout.
4. Add anything the generator missed. Printed boxes can be counted per page to find a gap.

Then rename the `page_<n>` sections to group fields by where they sit on the form (`section_i_employer`), and give repeating rows `repeat`.

## Adding a form or revision

1. Put `blank.pdf` and a `config.toml` in `definitions/<form_slug>/<revision>/`. Use the same `form_slug` as the other revisions of the form, and a unique `document_type`.
2. Generate and check the spec as above.
3. For a new revision of an existing form, compare it with the previous revision's `spec.yaml` and carry over the paths and labels that did not change.
4. Run `make pull-forms` to regenerate `forms_generated.json`.
5. Validate against filled-in copies of both kinds (fillable and flat), not just the blank form.
