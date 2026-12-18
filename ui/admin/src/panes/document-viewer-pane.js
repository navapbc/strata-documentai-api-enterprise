/**
 * Document viewer pane - two-panel preview + detail.
 *
 * Usage:
 *   const pane = mount(root);
 *   pane.show(docs);        // render a list of docs grouped by date, auto-select first
 *   pane.select(jobId);     // load detail + preview for a specific job
 *   pane.clear();
 *   pane.unmount();
 */
import * as DocumentsService from "../services/documents.js";
import * as Helpers from "../utils/helpers.js";
import { BADGE } from "../utils/helpers.js";
import { RESPONSE_CODE_LABELS } from "../../../shared/utils/labels.js";
import * as Session from "../../../shared/utils/session.js";
import { relativeTime } from "../../../shared/utils/dates.js";
import * as pdfjsLib from "pdfjs-dist";
import { isHideSensitiveData } from "../../../shared/utils/hide-sensitive-data.js";
import { h } from "../utils/dom.js";
import { tpl } from "../utils/tpl.js";
import {
  extractGeometry,
  renderBboxOverlay,
  clearBboxOverlay,
  renderExtractedData,
  renderPreview,
  linkFieldHighlighting,
  markFieldsWithGeometry,
  PREVIEWABLE_TYPES,
} from "../../../shared/components/document-viewer.js";
import { renderDocumentDetailSections } from "../../../shared/components/document-detail.js";
import html from "./document-viewer-pane.html";

const tmpl = tpl(html);

export function mount(root) {
  root.replaceChildren(tmpl());

  const previewPanel = root.querySelector("#doc-pane-preview");
  const detailContent = root.querySelector("#doc-pane-detail-content");
  const backBtn = root.querySelector("#doc-viewer-back");

  let activeJobId = null;
  let fieldGeometry = null;
  let resizeObserver = null;

  linkFieldHighlighting(detailContent, previewPanel);

  // Mobile/tablet: the list and detail share one narrow column, so selecting
  // a document switches to a full-width detail view instead of showing both
  // at once. Desktop's wide layout ignores this class entirely.
  function showMobileDetail() {
    root.closest(".filter-layout--doc-viewer")?.classList.add("mobile-detail-active");
  }

  backBtn.addEventListener("click", () => {
    root.closest(".filter-layout--doc-viewer")?.classList.remove("mobile-detail-active");
  });

  function hide() {
    activeJobId = null;
    root.style.display = "none";
  }

  function clear() {
    activeJobId = null;
    fieldGeometry = null;
    if (resizeObserver) {
      resizeObserver.disconnect();
      resizeObserver = null;
    }
    clearBboxOverlay(previewPanel);
    detailContent.innerHTML = "";
    root.style.display = "";
    previewPanel.innerHTML = '<p class="empty-state">Select a document to preview</p>';
    previewPanel.classList.remove("watermarked", "watermark-block");
  }

  function unmount() {
    if (resizeObserver) {
      resizeObserver.disconnect();
      resizeObserver = null;
    }
    root.replaceChildren();
  }

  function groupByDate(docs) {
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const yesterday = new Date(today);
    yesterday.setDate(yesterday.getDate() - 1);
    const groups = new Map();
    for (const doc of docs) {
      const d = new Date(doc.createdAt);
      d.setHours(0, 0, 0, 0);
      let label;
      if (d.getTime() === today.getTime()) {
        label = "Today";
      } else if (d.getTime() === yesterday.getTime()) {
        label = "Yesterday";
      } else {
        label = d.toLocaleDateString(undefined, {
          month: "short",
          day: "numeric",
          year: d.getFullYear() !== today.getFullYear() ? "numeric" : undefined,
        });
      }
      if (!groups.has(label)) {
        groups.set(label, []);
      }
      groups.get(label).push(doc);
    }
    return groups;
  }

  const STATUS_BADGE = {
    success: [BADGE.SUCCESS, "Extracted"],
    deleted: [BADGE.NEUTRAL, "Deleted"],
    failed: [BADGE.DANGER, "Failed"],
    conversion_failed: [BADGE.DANGER, "Failed"],
    malware_detected: [BADGE.DANGER, "Failed"],
    password_protected: [BADGE.DANGER, "Failed"],
    timed_out: [BADGE.DANGER, "Failed"],
    not_implemented: [BADGE.DANGER, "Failed"],
    started: [BADGE.NEUTRAL, "Processing"],
    not_started: [BADGE.NEUTRAL, "Processing"],
    pending_upload: [BADGE.NEUTRAL, "Processing"],
    pending_image_optimization: [BADGE.NEUTRAL, "Processing"],
  };
  const DEFAULT_BADGE = [BADGE.WARNING, "Not Extracted"];

  function buildListItem(listEl, doc) {
    const [cls, label] = STATUS_BADGE[doc.processStatus] ?? DEFAULT_BADGE;
    const badge = doc.processStatus ? h("span", { className: `badge ${cls}` }, label) : null;
    const responseLabel =
      doc.matchedDocumentClass ||
      (doc.responseCode
        ? (RESPONSE_CODE_LABELS[doc.responseCode] ?? `Code ${doc.responseCode}`)
        : null);
    const li = h(
      "li",
      {
        className: `doc-list-item${doc.jobId === activeJobId ? " active" : ""}`,
        "data-job-id": doc.jobId,
      },
      h("div", { className: "doc-list-name" }, doc.fileName || doc.jobId?.slice(0, 8) || "-"),
      h(
        "div",
        { className: "doc-list-meta" },
        ...(badge ? [badge] : []),
        h("span", { className: "doc-list-time" }, relativeTime(doc.createdAt)),
      ),
      ...(responseLabel ? [h("div", { className: "doc-list-response-code" }, responseLabel)] : []),
    );
    li.addEventListener("click", () => {
      activeJobId = doc.jobId;
      listEl.querySelectorAll(".doc-list-item").forEach((el) => el.classList.remove("active"));
      li.classList.add("active");
      loadDetail(doc.jobId);
      showMobileDetail();
    });
    return li;
  }

  function show(listEl, docs, { autoSelect = true } = {}) {
    listEl.innerHTML = "";
    const groups = groupByDate(docs);
    for (const [label, group] of groups) {
      listEl.appendChild(h("li", { className: "doc-list-heading filter-field-label" }, label));
      for (const doc of group) {
        listEl.appendChild(buildListItem(listEl, doc));
      }
    }
    if (autoSelect && docs.length) {
      activeJobId = docs[0].jobId;
      listEl.querySelector(`[data-job-id="${docs[0].jobId}"]`)?.classList.add("active");
      loadDetail(docs[0].jobId);
    }
  }

  function append(listEl, docs) {
    const groups = groupByDate(docs);
    for (const [label, group] of groups) {
      // Only add a heading if it doesn't already exist in the list
      const existing = [...listEl.querySelectorAll(".doc-list-heading")].find(
        (el) => el.textContent === label,
      );
      if (!existing) {
        listEl.appendChild(h("li", { className: "doc-list-heading filter-field-label" }, label));
      }
      for (const doc of group) {
        listEl.appendChild(buildListItem(listEl, doc));
      }
    }
  }

  async function select(listEl, jobId) {
    activeJobId = jobId;
    listEl.querySelectorAll(".doc-list-item").forEach((el) => el.classList.remove("active"));
    listEl.querySelector(`[data-job-id="${jobId}"]`)?.classList.add("active");
    await loadDetail(jobId);
  }

  async function loadDetail(jobId) {
    detailContent.textContent = "Loading...";
    fieldGeometry = null;
    if (resizeObserver) {
      resizeObserver.disconnect();
      resizeObserver = null;
    }
    clearBboxOverlay(previewPanel);
    try {
      const detail = await DocumentsService.get(jobId, {
        includeExtractedData: true,
        includeBoundingBox: true,
      });
      if (detail.fields) {
        fieldGeometry = extractGeometry(detail.fields);
      }
      renderDetail(detail);
      // loadPreview has its own try/catch - a 404 on a purged file won't
      // reach this outer catch or overwrite the already-rendered detail.
      await loadPreview(jobId, detail.contentType, detail.processStatus);
      // For images, render bbox overlay after the preview is in the DOM.
      // For PDFs, onRender inside loadPreview handles it after all pages are drawn.
      if (fieldGeometry && detail.contentType !== "application/pdf") {
        const { observer, rerender } = renderBboxOverlay(previewPanel, fieldGeometry);
        resizeObserver = observer;
        previewPanel._bboxRerender = rerender;
        markFieldsWithGeometry(detailContent, fieldGeometry);
      } else if (fieldGeometry) {
        markFieldsWithGeometry(detailContent, fieldGeometry);
      } else if (detail.fields && Object.keys(detail.fields).length) {
        // Only meaningful when there are fields to locate; an empty result
        // already says "No fields extracted".
        if (!detailContent.querySelector(".bbox-unavailable-note")) {
          const p = document.createElement("p");
          p.className = "bbox-unavailable-note empty-state";
          p.textContent = "Bounding box data is not available for this document.";
          detailContent.appendChild(p);
        }
      }
    } catch (e) {
      detailContent.textContent = e.message;
    }
  }

  async function loadPreview(jobId, contentType, processStatus) {
    previewPanel._bboxRerender = null; // drop the previous document's overlay
    if (processStatus === "password_protected") {
      previewPanel.innerHTML =
        '<p class="empty-state">Preview unavailable - document is password protected</p>';
      return;
    }
    if (!PREVIEWABLE_TYPES.includes(contentType)) {
      previewPanel.innerHTML =
        '<p class="empty-state">Preview not available for this file type</p>';
      return;
    }
    previewPanel.innerHTML = '<p class="empty-state">Loading preview…</p>';
    try {
      const resp = await DocumentsService.getPreviewUrl(jobId);
      renderPreview(previewPanel, {
        url: resp.url,
        contentType,
        watermarkEmail: isHideSensitiveData() ? "user@example.com" : Session.getEmail() || "",
        pdfjsLib,
        onRotate: () => previewPanel._bboxRerender?.(),
        onRender: () => {
          if (fieldGeometry) {
            resizeObserver?.disconnect();
            const { observer, rerender } = renderBboxOverlay(previewPanel, fieldGeometry);
            resizeObserver = observer;
            previewPanel._bboxRerender = rerender;
          }
        },
      });
    } catch (e) {
      // eslint-disable-next-line no-unsanitized/property -- e.message escaped with Helpers.esc()
      previewPanel.innerHTML = `<p class="empty-state">${e.status === 404 ? Helpers.esc(e.message) : "Preview unavailable"}</p>`;
      previewPanel.classList.remove("watermarked", "watermark-block");
    }
  }

  function renderDetail(doc) {
    const sections = renderDocumentDetailSections(doc, {
      showTenant: true,
      presented: isHideSensitiveData(),
    });
    sections.push(
      renderExtractedData(doc.fields, { revealed: true, maskable: false }) ||
        '<p class="empty-state">No fields extracted</p>',
    );
    // eslint-disable-next-line no-unsanitized/property -- server data rendered with esc()
    detailContent.innerHTML = sections.join("");
  }

  function hasSelection() {
    return activeJobId !== null;
  }

  function getActiveJobId() {
    return activeJobId;
  }

  return { show, append, select, clear, hide, hasSelection, getActiveJobId, unmount };
}
