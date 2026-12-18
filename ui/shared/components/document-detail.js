/**
 * Document metadata sections (Overview / Tenant / Classification / Processing)
 * shared by the admin document pane and the demo results panel. Styles live in
 * shared/styles/document-detail.css.
 */

import { esc, formatFileSize } from "../utils/helpers.js";
import { formatDateTime } from "../utils/dates.js";
import { MASKED_VALUE } from "../utils/hide-sensitive-data.js";
import {
  EXTRACTION_METHOD_LABELS,
  OPERATION_LABELS,
  PIPELINE_STEP_LABELS,
  RESPONSE_CODE_LABELS,
} from "../utils/labels.js";

/** Format a USD cost value with enough precision to be readable without noise. */
function _formatCost(usd) {
  if (usd === 0) {
    return "$0.00";
  }
  if (usd >= 0.01) {
    return `$${usd.toFixed(4)}`;
  }
  return `$${usd.toPrecision(3)}`;
}

/**
 * Render one titled key/value table. Rows with an empty value are dropped and
 * a section with no rows renders as "".
 * @param {string} title
 * @param {Array<[string, unknown]>} fields - [label, value] pairs
 * @returns {string} HTML string (all values escaped)
 */
export function renderDetailSection(title, fields) {
  const rows = fields
    .filter(([, val]) => val != null && val !== "" && val !== "-")
    .map(
      ([label, val]) =>
        `<tr><td class="detail-label">${esc(label)}</td><td>${esc(String(val))}</td></tr>`,
    )
    .join("");
  if (!rows) {
    return "";
  }
  return `<table class="detail-table detail-section"><thead><tr><th colspan="2">${esc(title)}</th></tr></thead><tbody>${rows}</tbody></table>`;
}

/**
 * Render the document metadata sections (Overview, Tenant, Classification,
 * Processing) shared by the admin document pane and the demo results panel.
 * @param {Object} doc - DocumentDetail API response
 * @param {object} [opts]
 * @param {boolean} [opts.showTenant=true] - include the Tenant section
 * @param {boolean} [opts.presented=false] - mask tenant / class (sensitive data hidden)
 * @returns {string[]} HTML strings, one per section ("" for empty sections)
 */
export function renderDocumentDetailSections(
  doc,
  { showTenant = true, presented = false } = {},
) {
  const seconds = (val) => (val != null ? `${val}s` : null);
  const costSection = (() => {
    // no total means the record has no cost data (it predates cost tracking)
    if (doc.totalCostUsd == null && !doc.costEstimate?.length) {
      return "";
    }
    const grouped = new Map();
    for (const {
      type,
      name,
      pipelineStep,
      operation,
      unit,
      costUsd,
      quantity,
    } of doc.costEstimate ?? []) {
      const key = `${pipelineStep} / ${operation}`;
      if (!grouped.has(key)) {
        grouped.set(key, {
          type,
          name,
          total: 0,
          inTokens: null,
          outTokens: null,
          pages: null,
        });
      }
      const g = grouped.get(key);
      g.total += costUsd;
      if (quantity != null) {
        if (unit === "in") {
          g.inTokens = (g.inTokens ?? 0) + quantity;
        } else if (unit === "out") {
          g.outTokens = (g.outTokens ?? 0) + quantity;
        } else if (unit === "pages") {
          g.pages = (g.pages ?? 0) + quantity;
        }
      }
    }
    const rows = [];
    let lineTotal = 0;

    for (const [
      key,
      { type, name, total, inTokens, outTokens, pages },
    ] of grouped) {
      lineTotal += total;
      const [step, op] = key.split(" / ");
      const label = `${PIPELINE_STEP_LABELS[step] ?? step} / ${OPERATION_LABELS[op] ?? op}`;
      let costDisplay;
      if (type === "service" && pages != null && pages > 0) {
        const rate = total / pages;
        costDisplay = `${pages} ${pages === 1 ? "page" : "pages"} × ${_formatCost(rate)} = ${_formatCost(total)}`;
      } else if (type === "model" && (inTokens != null || outTokens != null)) {
        const parts = [];
        if (inTokens != null) {
          parts.push(`${inTokens.toLocaleString()} in`);
        }
        if (outTokens != null) {
          parts.push(`${outTokens.toLocaleString()} out`);
        }
        costDisplay = `${parts.join(" / ")} tokens = ${_formatCost(total)}`;
      } else {
        costDisplay = _formatCost(total);
      }
      rows.push(`<tr>
        <td class="detail-label">${esc(label)}${name ? `<br><span class="detail-sublabel">${esc(name)}</span>` : ""}</td>
        <td>${esc(costDisplay)}</td>
      </tr>`);
    }

    if (grouped.size === 0) {
      rows.push(`<tr>
        <td class="detail-label" colspan="2">No billable calls were recorded for this document.</td>
      </tr>`);
    }

    const grandTotal = doc.totalCostUsd ?? lineTotal;
    rows.push(`<tr class="cost-total-row">
      <td class="detail-label">Total</td>
      <td><strong>${esc(_formatCost(grandTotal))}</strong></td>
    </tr>`);
    return `<table class="detail-table detail-section cost-section">
      <thead><tr><th colspan="2">Estimated processing cost</th></tr></thead>
      <tbody>${rows.join("")}</tbody>
    </table>`;
  })();
  return [
    renderDetailSection("Overview", [
      ["File Name", doc.fileName],
      ["Content Type", doc.contentType],
      ["Pages", doc.pagesDetected],
      ["Size", formatFileSize(doc.fileSizeBytes)],
      ["External ID", doc.externalDocumentId],
      ["Batch ID", doc.batchId],
      ["Created", formatDateTime(doc.createdAt)],
    ]),
    showTenant
      ? renderDetailSection("Tenant", [
          [
            "Tenant",
            presented ? (doc.maskedTenantId ?? doc.tenantId) : doc.tenantId,
          ],
          ["API Key", presented ? MASKED_VALUE : doc.apiKeyName],
        ])
      : "",
    renderDetailSection("Classification", [
      ["Document Class", presented ? MASKED_VALUE : doc.matchedDocumentClass],
      [
        "Classification Confidence",
        doc.matchedBlueprintConfidence != null
          ? `${(doc.matchedBlueprintConfidence * 100).toFixed(1)}%`
          : null,
      ],
    ]),
    renderDetailSection("Processing", [
      ["Job ID", doc.jobId],
      ["Extraction Status", doc.processStatus],
      ["Upload Category", doc.documentCategory],
      ["Total Duration", seconds(doc.totalProcessingTimeSeconds)],
      ["Extraction Duration", seconds(doc.bdaProcessingTimeSeconds)],
      ["Extraction Region", doc.bdaRegionUsed],
      [
        "Extraction Method",
        doc.extractionMethod
          ? (EXTRACTION_METHOD_LABELS[doc.extractionMethod] ??
            doc.extractionMethod)
          : null,
      ],
      [
        "API Response",
        doc.responseCode
          ? `${doc.responseCode} - ${RESPONSE_CODE_LABELS[doc.responseCode] ?? doc.responseCode}`
          : null,
      ],
      ["Retries", doc.retryCount],
      ["Error", doc.errorMessage],
    ]),
    costSection,
  ];
}
