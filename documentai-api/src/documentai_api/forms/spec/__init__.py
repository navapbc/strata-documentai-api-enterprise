"""Standard form registry: loads YAML definitions and detects matching forms.

The registry walks the forms directory (definitions/) and loads every
spec.yaml it finds, wherever it sits: one self-contained mapping file per revision, e.g.
  <form_slug>/<revision>/spec.yaml

Each file's [meta] table declares form_slug (shared by a form's revisions), revision, footer (used
to detect the revision from the printed footer) and optionally title.

Every other key is one field, keyed by schema path:

  section.field                    e.g. tell-us-about-you.name
  section.table.index.field        e.g. people-in-your-home.person_identity.0.name

Shorthand headers expand to full entries:

  prefix:
    fields:
      name: "Label"                _fields shorthand: one entry per field, _page/_type defaults

  prefix:
    type: checkbox_yes_no          expands to prefix.yes_checkbox / prefix.no_checkbox

  section.template:
    each: [name1, name2]           each header: section.template.field entries become one group
    fields:                        per name -> section.<name>.field (fixed, labelled rows)
      field: "Label"

  section.table:
    repeat: N                      repeat header: section.table.field entries become N indexed rows
    fields:                        of a repeating table (optional pages: [...], one per row)
      field: "Label"

  section.table.child:
    repeat: N                      nested repeat: a table inside every row of section.table
    fields:
      field: "Label"

Field entries accept acroform, acroform_values, type, format, label (and for radios: options,
options_placement, circle_position). [meta] may also set options_placement and circle_position
as defaults (see forms/README.md).

Detection is a dict lookup: form_id -> FormDefinition.

Submodules:
  types          — dataclasses and constants (FormDefinition, RevisionDefinition, SpecField, ...)
  registry       — registry loading and lookup (get_registry, get_form_definition, match_revision, ...)
  spec_parser    — low-level YAML loader (load_spec_parser)
  spec_expander  — shorthand expansion passes (expand_spec, RepeatExpansion)
  spec_validator — structural validation (validate_metadata, validate_row_keys)
  spec_loader    — field registration and revision assembly (load_revision)
"""
