"""Textract standard form extractor.

Maps Textract KV, table, and radio output to a form schema defined in YAML. Called by the
result-processor Lambda once Textract output is available.

  extractor    entry point (`match_form_output`) and the pass order
  labels       label / value passes
  tables       table-driven passes
  checkboxes   yes/no and labelled checkbox passes
  radios       radio group pass
  collector    accumulates the values the passes read
  common       helpers shared by the passes
"""

from documentai_api.extractors.flatform.extractor import match_form_output

__all__ = ["match_form_output"]
