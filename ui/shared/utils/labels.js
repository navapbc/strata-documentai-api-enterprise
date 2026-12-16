// Keep every code quoted: they're string codes, and "000" needs quotes anyway.
// prettier-ignore
export const RESPONSE_CODE_LABELS = {
  "000": "Document validation passed",
  "002": "No matching blueprint found",
  "003": "Document not processed - AI consent not provided",
  "004": "Document not chosen for extraction",
  "005": "Skipped per preclassification",
  "006": "Tenant disabled blueprint",
  "101": "Missing fields",
  "102": "Document category mismatch",
  "103": "No document detected",
  "104": "Document is blurry",
  "105": "Average field confidence below tenant threshold",
  "106": "Password protected document",
  "107": "Fewer pages received than expected",
  "108": "Malware detected",
  "400": "Multiple documents detected on single page",
  "401": "Pages are not continuations of a single document instance",
  "999": "Internal processing error",
};

export const EXTRACTION_METHOD_LABELS = {
  bda: "BDA",
  textract: "Textract",
  "ocr-mapping": "OCR Mapping",
};

export const PIPELINE_STEP_LABELS = {
  extraction: "Extraction",
  preclassification: "Preclassification",
};

export const OPERATION_LABELS = {
  customOutput: "Custom Output",
  standardOutput: "Standard Output",
  analyzeId: "Analyze ID",
  analyzeDocumentForms: "Analyze Document (Forms)",
  analyzeDocumentTables: "Analyze Document (Tables)",
  analyzeDocumentLayout: "Analyze Document (Layout)",
  detectDocumentText: "Detect Document Text",
  ocrMapping: "OCR Mapping",
  blueprintMatch: "Blueprint Match",
  classification: "Classification",
  crop: "Crop",
  supplemental: "Supplemental",
};
