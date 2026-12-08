export const BADGE = {
  SUCCESS: "badge-success",
  DANGER: "badge-danger",
  NEUTRAL: "badge-neutral",
  WARNING: "badge-warning",
  INFO: "badge-info",
};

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
  "400": "Multiple documents detected on single page",
  "401": "Pages are not continuations of a single document instance",
  "999": "Internal processing error",
};

export const EXTRACTION_METHOD_LABELS = {
  bda: "BDA",
  textract: "Textract",
  "ocr-mapping": "OCR Mapping",
};

/**
 * Human-readable file size: KB below 1 MB, MB from 1 MB up.
 * @param {number|null|undefined} bytes
 * @returns {string|null} null when the size is unknown
 */
export function formatFileSize(bytes) {
  if (bytes == null) {
    return null;
  }
  const mb = bytes / (1024 * 1024);
  return mb >= 1 ? `${mb.toFixed(1)} MB` : `${(bytes / 1024).toFixed(1)} KB`;
}

export function esc(str) {
  const el = document.createElement("span");
  el.textContent = str || "";
  return el.innerHTML;
}

export function showLoading(tbody, emptyEl) {
  if (emptyEl) {
    emptyEl.classList.add("hidden");
  }
  tbody.innerHTML =
    '<tr><td colspan="99" style="text-align:center;color:#9ca3af;padding:2rem;font-style:italic;">Loading…</td></tr>';
}

/**
 * Inject action elements into the shared #view-actions container.
 * Clears previous actions first.
 * @param  {...Node} elements
 */
export function setViewActions(...elements) {
  const container = document.querySelector("#view-actions");
  if (!container) {
    return;
  }
  container.replaceChildren(...elements);
}

/**
 * Clear the shared #view-actions container.
 */
export function clearViewActions() {
  const container = document.querySelector("#view-actions");
  if (container) {
    container.replaceChildren();
  }
}

/**
 * Sort an array by a direct property key.
 * Uses locale-aware, numeric-aware string comparison so ISO dates and numbers sort correctly.
 * @param {any[]} rows
 * @param {string|null} col - property key to sort by; pass null to skip sorting
 * @param {'asc'|'desc'} dir
 */
export function sortRows(rows, col, dir = "asc") {
  if (!col) {
    return rows;
  }
  return [...rows].sort((a, b) => {
    const av = a[col] ?? "";
    const bv = b[col] ?? "";
    const cmp = String(av).localeCompare(String(bv), undefined, {
      numeric: true,
      sensitivity: "base",
    });
    return dir === "desc" ? -cmp : cmp;
  });
}

/**
 * Attach click-to-sort behaviour to all th[data-col] elements inside thead.
 * Marks the active column with th-sort-asc / th-sort-desc classes.
 * Calls onChange(col, dir) whenever the sort changes.
 * Returns a cleanup function.
 * @param {HTMLTableSectionElement} thead
 * @param {(col: string, dir: 'asc'|'desc') => void} onChange
 */
export function bindSortHeaders(thead, onChange) {
  thead
    .querySelectorAll("th[data-col]")
    .forEach((th) => th.classList.add("th-sortable"));
  function handleClick(e) {
    const th = e.target.closest("th[data-col]");
    if (!th) {
      return;
    }
    const wasAsc = th.classList.contains("th-sort-asc");
    const dir = wasAsc ? "desc" : "asc";
    thead
      .querySelectorAll("th[data-col]")
      .forEach((t) => t.classList.remove("th-sort-asc", "th-sort-desc"));
    th.classList.add(dir === "asc" ? "th-sort-asc" : "th-sort-desc");
    onChange(th.dataset.col, dir);
  }
  thead.addEventListener("click", handleClick);
  return () => thead.removeEventListener("click", handleClick);
}
