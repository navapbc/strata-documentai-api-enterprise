import * as Session from "../../../../shared/utils/session.js";
import * as Toast from "../../../../shared/components/toast.js";
import * as Documents from "../../services/documents.js";
import * as pdfjsLib from "pdfjs-dist";
import { h } from "../../../../shared/utils/dom.js";
import { tpl } from "../../../../shared/utils/tpl.js";
import { esc } from "../../../../shared/utils/helpers.js";
import { createElapsedTimer } from "../../../../shared/utils/elapsed-timer.js";
import {
  extractGeometry,
  renderBboxOverlay,
  renderExtractedData,
  markFieldsWithGeometry,
  renderPreview,
  linkFieldHighlighting,
} from "../../../../shared/components/document-viewer.js";
import { renderDocumentDetailSections } from "../../../../shared/components/document-detail.js";
import html from "./upload.html";

const tmpl = tpl(html);

const POLL_INTERVAL_MS = 3000;

function formatRelativeDate(iso) {
  if (!iso) {
    return "-";
  }
  const diff = Date.now() - new Date(iso).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) {
    return "just now";
  }
  if (mins < 60) {
    return `${mins}m ago`;
  }
  const hours = Math.floor(mins / 60);
  if (hours < 24) {
    return `${hours}h ago`;
  }
  const days = Math.floor(hours / 24);
  if (days === 1) {
    return "yesterday";
  }
  if (days < 7) {
    return `${days} days ago`;
  }
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

const STATUS_LABELS = {
  success: "Extracted",
  no_custom_blueprint_matched: "No blueprint",
  not_started: "Pending",
  started: "Processing",
  pending_upload: "Uploading",
  pending_image_optimization: "Processing",
  failed: "Failed",
};

function formatStatus(doc) {
  if (doc.processStatus === "success" && doc.matchedBlueprint) {
    return doc.matchedBlueprint;
  }
  return STATUS_LABELS[doc.processStatus] ?? doc.processStatus;
}
const POLL_TIMEOUT_MS = 120000;

let _root = null;
let _fileInput, _runBtn, _dropzone, _dropzoneIdle, _dropzoneSelected;
let _fileName,
  _fileClear,
  _elapsed,
  _results,
  _previewPanel,
  _detailPanel,
  _historyList,
  _mobilePreview,
  _mobileClear;
let _tabs = null;

function initTabs(root) {
  _tabs = root.querySelectorAll(".demo-tab");
  _tabs.forEach((btn) => btn.addEventListener("click", () => switchTab(btn.dataset.tab)));
  switchTab("upload");
}

function switchTab(name) {
  if (!_tabs) {
    return;
  }
  _tabs.forEach((btn) => btn.classList.toggle("active", btn.dataset.tab === name));
  _root.querySelectorAll("[data-tab-panel]").forEach((el) => {
    el.classList.toggle("tab-active", el.dataset.tabPanel === name);
  });
  // Results is the only tab backed by two panels (preview + detail) that need
  // to be laid out together instead of filling the single active-panel cell.
  _root.querySelector(".demo-three-panel")?.classList.toggle("tab-results", name === "results");
}
let _selectedFile = null;
let _abortController = null;
let _onLogout = null;
let _elapsedTimer = null;

export function onLogout(callback) {
  _onLogout = callback;
}

export function mount(root) {
  _root = root;
  root.replaceChildren(tmpl());

  root.querySelector("#demo-user-email").textContent = Session.getEmail() || "";
  root.querySelector("#demo-logout-btn").addEventListener("click", () => {
    if (_onLogout) {
      _onLogout();
    }
  });

  _fileInput = root.querySelector("#demo-file-input");
  _runBtn = root.querySelector("#demo-run-btn");
  _dropzone = root.querySelector("#demo-dropzone");
  _dropzoneIdle = root.querySelector("#demo-dropzone-idle");
  _dropzoneSelected = root.querySelector("#demo-dropzone-selected");
  _fileName = root.querySelector("#demo-file-name");
  _fileClear = root.querySelector("#demo-file-clear");
  _elapsed = root.querySelector("#demo-elapsed");
  _results = root.querySelector("#demo-results");
  _previewPanel = root.querySelector("#demo-preview-panel");
  _detailPanel = root.querySelector("#demo-detail-panel");
  _historyList = root.querySelector("#demo-history-list");

  _mobilePreview = root.querySelector("#demo-mobile-preview");
  _mobileClear = root.querySelector("#demo-mobile-clear");
  _mobileClear.addEventListener("click", clearFile);
  root.querySelector("#demo-choose-btn").addEventListener("click", () => _fileInput.click());

  // Hover a field row -> highlight its bounding box in the preview.
  initTabs(root);
  linkFieldHighlighting(_results, _previewPanel);

  _dropzone.addEventListener("click", (e) => {
    if (e.target === _fileClear || _fileClear.contains(e.target)) {
      return;
    }
    _fileInput.click();
  });

  _fileInput.addEventListener("change", () => {
    if (_fileInput.files[0]) {
      setFile(_fileInput.files[0]);
    }
  });

  _fileClear.addEventListener("click", (e) => {
    e.stopPropagation();
    clearFile();
  });

  _dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    _dropzone.classList.add("drag-over");
  });
  _dropzone.addEventListener("dragleave", () => _dropzone.classList.remove("drag-over"));
  _dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    _dropzone.classList.remove("drag-over");
    if (e.dataTransfer?.files[0]) {
      setFile(e.dataTransfer.files[0]);
    }
  });

  _runBtn.addEventListener("click", runExtraction);
  loadHistory();
}

export function unmount() {
  if (_abortController) {
    _abortController.abort();
  }
  if (_elapsedTimer) {
    _elapsedTimer.stop();
  }
}

function setFile(file) {
  // Track the selected file directly rather than round-tripping through
  // _fileInput.files (which would require DataTransfer). The demo reads the
  // file in JS and uploads via fetch, so the native input never needs it.
  _selectedFile = file;
  _fileName.textContent = file.name;
  _dropzoneIdle.classList.add("hidden");
  _dropzoneSelected.classList.remove("hidden");
  _mobileClear.classList.remove("hidden");
  if (file.type.startsWith("image/")) {
    const img = document.createElement("img");
    img.src = URL.createObjectURL(file);
    img.onload = () => URL.revokeObjectURL(img.src);
    _mobilePreview.querySelector("img,p:not(.demo-mobile-preview-hint)")?.remove();
    _mobilePreview.querySelector(".demo-mobile-preview-hint").before(img);
  } else {
    const p = document.createElement("p");
    p.className = "demo-mobile-pdf-name";
    p.textContent = file.name;
    _mobilePreview.querySelector("img,p:not(.demo-mobile-preview-hint)")?.remove();
    _mobilePreview.querySelector(".demo-mobile-preview-hint").before(p);
  }
  _mobilePreview.querySelector(".demo-mobile-preview-hint").classList.add("hidden");
  _runBtn.disabled = false;
}

function clearFile() {
  _selectedFile = null;
  _fileInput.value = "";
  _dropzoneIdle.classList.remove("hidden");
  _dropzoneSelected.classList.add("hidden");
  _mobileClear.classList.add("hidden");
  _mobilePreview.querySelector("img,p:not(.demo-mobile-preview-hint)")?.remove();
  _mobilePreview.querySelector(".demo-mobile-preview-hint").classList.remove("hidden");
  _runBtn.disabled = true;
}

async function loadHistory(activeJobId = null) {
  if (!_historyList) {
    return;
  }
  _historyList.replaceChildren(h("li", { className: "empty-state" }, "Loading documents…"));
  try {
    const resp = await Documents.list({ isDemo: true, limit: 20 });
    const docs = resp.documents || [];
    _historyList.replaceChildren();
    if (!docs.length) {
      _historyList.appendChild(h("li", { className: "empty-state" }, "No documents yet"));
      return;
    }
    for (const doc of docs) {
      const name = doc.fileName || doc.jobId?.slice(0, 8);
      const li = h(
        "li",
        { className: "demo-history-item" },
        h("span", { className: "demo-history-name", title: name }, name),
        h(
          "span",
          { className: "demo-history-meta" },
          `${formatStatus(doc)} · ${formatRelativeDate(doc.createdAt)}`,
        ),
      );
      li.addEventListener("click", () => {
        _historyList
          .querySelectorAll(".demo-history-item")
          .forEach((el) => el.classList.remove("active"));
        li.classList.add("active");
        loadDocument(doc.jobId);
        switchTab("results");
      });
      if (activeJobId && doc.jobId === activeJobId) {
        li.classList.add("active");
      }
      _historyList.appendChild(li);
    }
  } catch {
    // History is optional - clear the loading placeholder and stay quiet.
    _historyList.replaceChildren();
  }
}

let _uploading = false;

async function runExtraction() {
  const file = _selectedFile;
  if (!file || _uploading) {
    return;
  }

  _uploading = true;
  _runBtn.disabled = true;
  _abortController = new AbortController();
  _elapsed.classList.remove("hidden");
  _results.classList.add("hidden");
  _elapsedTimer = createElapsedTimer((s) => (_elapsed.textContent = `Processing… ${s}s`));
  _elapsedTimer.start();

  try {
    const { jobId } = await Documents.upload(file, _abortController.signal);
    const result = await pollForCompletion(jobId);
    renderResults(result);
    loadPreview(result);
    clearFile();
    await loadHistory(jobId);
    switchTab("results");
  } catch (e) {
    if (e.name !== "AbortError") {
      Toast.show(`Extraction failed: ${e.message}`, "error");
    }
  } finally {
    _uploading = false;
    _elapsedTimer.stop();
    _elapsed.classList.add("hidden");
    _runBtn.disabled = !_selectedFile;
    _abortController = null;
  }
}

async function pollForCompletion(jobId) {
  const deadline = Date.now() + POLL_TIMEOUT_MS;
  const PENDING = new Set([
    "not_started",
    "started",
    "pending_image_optimization",
    "pending_upload",
  ]);

  while (Date.now() < deadline) {
    if (_abortController?.signal.aborted) {
      throw new DOMException("Aborted", "AbortError");
    }
    await new Promise((r) => setTimeout(r, POLL_INTERVAL_MS));
    if (_abortController?.signal.aborted) {
      throw new DOMException("Aborted", "AbortError");
    }

    const doc = await Documents.get(jobId, {
      includeExtractedData: true,
      includeBoundingBox: true,
    });
    if (!PENDING.has(doc.processStatus)) {
      return doc;
    }
  }

  throw new Error("Timed out waiting for results");
}

async function loadDocument(jobId) {
  _results.classList.add("hidden");
  _previewPanel.innerHTML = '<p class="empty-state">Loading…</p>';
  try {
    const doc = await Documents.get(jobId, {
      includeExtractedData: true,
      includeBoundingBox: true,
    });
    renderResults(doc);
    loadPreview(doc);
  } catch (e) {
    Toast.show(`Failed to load document: ${e.message}`, "error");
  }
}

let _resizeObserver = null;

function renderResults(doc) {
  _results.classList.remove("hidden");

  const sections = renderDocumentDetailSections(doc, { showTenant: false });
  const tableHtml = renderExtractedData(doc.fields, { revealed: true, maskable: false });
  sections.push(tableHtml || '<p class="empty-state">No fields extracted</p>');
  // eslint-disable-next-line no-unsanitized/property -- values escaped in shared renderers
  _results.innerHTML = sections.join("");
}

async function loadPreview(doc) {
  _previewPanel.replaceChildren();
  if (_resizeObserver) {
    _resizeObserver.disconnect();
    _resizeObserver = null;
  }

  let previewUrl = null;
  try {
    const resp = await Documents.getPreviewUrl(doc.jobId);
    previewUrl = resp.url;
  } catch (e) {
    // eslint-disable-next-line no-unsanitized/property -- e.message escaped with esc()
    _previewPanel.innerHTML = `<p class="empty-state">${e.status === 404 ? esc(e.message) : "Preview unavailable"}</p>`;
    return;
  }

  if (!previewUrl) {
    _previewPanel.innerHTML = '<p class="empty-state">Preview unavailable</p>';
    return;
  }

  _previewPanel._bboxRerender = null;
  renderPreview(_previewPanel, {
    url: previewUrl,
    contentType: doc.contentType,
    watermarkEmail: Session.getEmail() || "",
    pdfjsLib,
    onRotate: () => _previewPanel._bboxRerender?.(),
    onRender: () => {
      const geo = extractGeometry(doc.fields || {});
      if (geo) {
        _resizeObserver?.disconnect();
        const { observer, rerender } = renderBboxOverlay(_previewPanel, geo);
        _resizeObserver = observer;
        _previewPanel._bboxRerender = rerender;
      }
    },
  });

  const geo = extractGeometry(doc.fields || {});
  if (doc.contentType !== "application/pdf") {
    if (geo) {
      const { observer, rerender } = renderBboxOverlay(_previewPanel, geo);
      _resizeObserver = observer;
      _previewPanel._bboxRerender = rerender;
    } else if (doc.fields && Object.keys(doc.fields).length) {
      const note = document.createElement("p");
      note.className = "empty-state bbox-unavailable-note";
      note.textContent = "Bounding boxes not available for this document";
      _previewPanel.appendChild(note);
    }
  }
  markFieldsWithGeometry(_results, geo);
}
