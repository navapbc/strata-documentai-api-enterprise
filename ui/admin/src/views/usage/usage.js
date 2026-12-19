import * as UsageService from "../../services/usage.js";
import * as TenantContext from "../../state/tenant-context.js";
import * as Toast from "../../components/toast.js";
import { tpl } from "../../utils/tpl.js";
import { h } from "../../utils/dom.js";
import { formatFileSize } from "../../utils/helpers.js";
import { isHideSensitiveData } from "../../../../shared/utils/hide-sensitive-data.js";
import html from "./usage.html";

const tmpl = tpl(html);

// First year with usage reports; keep in sync with USAGE_FIRST_REPORT_YEAR in constants/metrics.py.
const FIRST_REPORT_YEAR = 2026;

let _root;
let _yearSelect, _monthSelect, _granularitySelect, _downloadBtn, _tableContainer, _empty;
let _currentData = [];
let _currentGranularity = "monthly";
let _tenantUnsub = null;
let _loadId = 0;

export function mount(root) {
  _root = root;
  root.replaceChildren(tmpl());

  _yearSelect = root.querySelector("#usage-year");
  _monthSelect = root.querySelector("#usage-month");
  _granularitySelect = root.querySelector("#usage-granularity");
  _downloadBtn = root.querySelector("#usage-download-btn");
  _tableContainer = root.querySelector("#usage-table-container");
  _empty = root.querySelector("#usage-empty");

  // Populate year select (current year back to FIRST_REPORT_YEAR)
  const now = new Date();
  // UTC so the offered years match the backend's UTC year bound.
  const currentYear = now.getUTCFullYear();
  for (let y = currentYear; y >= FIRST_REPORT_YEAR; y--) {
    const opt = document.createElement("option");
    opt.value = String(y);
    opt.textContent = String(y);
    _yearSelect.appendChild(opt);
  }
  _yearSelect.value = String(currentYear);
  _monthSelect.value = String(now.getUTCMonth() + 1).padStart(2, "0");

  _yearSelect.addEventListener("change", load);
  _monthSelect.addEventListener("change", load);
  _granularitySelect.addEventListener("change", () => {
    const isYtd = _granularitySelect.value === "ytd";
    _monthSelect.closest(".filter-field").classList.toggle("hidden", isYtd);
    load();
  });
  _downloadBtn.addEventListener("click", downloadCsv);

  _tenantUnsub = TenantContext.onChange(() => load());
  TenantContext.mountSelect(root.querySelector("#tenant-select"));

  load();
}

export function unmount(_root) {
  if (_tenantUnsub) {
    _tenantUnsub();
    _tenantUnsub = null;
  }
  const tenantSelect = _root?.querySelector("#tenant-select");
  if (tenantSelect) {
    TenantContext.unmountSelect(tenantSelect);
  }
  _root = null;
  _currentData = [];
}

async function load() {
  const year = _yearSelect.value;
  const month = `${year}-${_monthSelect.value}`;
  const tenantId = TenantContext.getTenantId();
  _currentGranularity = _granularitySelect.value;
  const thisLoad = ++_loadId;

  _empty.textContent = "Loading...";
  _empty.classList.remove("hidden");
  _downloadBtn.disabled = true;
  _downloadBtn.classList.add("hidden");
  _tableContainer.querySelectorAll("table").forEach((t) => t.remove());

  try {
    let data;
    if (_currentGranularity === "ytd") {
      const resp = await UsageService.get({
        year,
        granularity: "ytd",
        tenantId,
      });
      data = resp.months || [];
    } else {
      const resp = await UsageService.get({ month, granularity: _currentGranularity, tenantId });
      if (_currentGranularity === "daily") {
        data = _fillDailyGaps(month, resp.days || []);
      } else {
        data = resp.tenants || [];
      }
    }

    if (thisLoad !== _loadId) {
      return;
    }

    _currentData = data;
    renderTable();
  } catch (e) {
    if (thisLoad !== _loadId) {
      return;
    }
    _empty.textContent = `Failed to load: ${e.message}`;
    Toast.show(`Usage load failed: ${e.message}`, "error");
  }
}

function renderTable() {
  _tableContainer.querySelectorAll("table").forEach((t) => t.remove());

  if (!_currentData.length) {
    _empty.textContent = "No data available for this period.";
    _empty.classList.remove("hidden");
    _downloadBtn.disabled = true;
    return;
  }

  _empty.classList.add("hidden");
  if (!isHideSensitiveData()) {
    _downloadBtn.disabled = false;
    _downloadBtn.classList.remove("hidden");
  }

  // `short` labels each value when rows stack on phones (see .usage-table in
  // style.css). The first column is the row header, so it needs none.
  const metricColumns = [
    { key: "totalRecords", label: "Total Documents Received", short: "Documents" },
    { key: "totalPagesReceived", label: "Total Pages Received", short: "Pages" },
    { key: "totalFileSizeBytes", label: "Total Uploaded File Size", short: "Uploaded" },
    { key: "totalEstimatedCost", label: "Estimated Processing Cost", short: "Est. cost" },
  ];
  const columns =
    _currentGranularity === "daily"
      ? [{ key: "date", label: "Date" }, ...metricColumns]
      : _currentGranularity === "ytd"
        ? [{ key: "month", label: "Month" }, ...metricColumns]
        : [{ key: "tenantId", label: "Tenant" }, ...metricColumns];

  // Explicit roles keep this announced as a table on phones, where CSS turns
  // rows into grids (Safari drops table semantics when display changes). The
  // first cell is a row header so each value is read with its tenant/date.
  const rowCells = (values) =>
    columns.map((col, i) =>
      i === 0
        ? h(
            "th",
            { scope: "row", role: "rowheader", className: col.key === "tenantId" ? "cell-id" : "" },
            formatCell(col.key, values[col.key]),
          )
        : h("td", { role: "cell", "data-label": col.short }, formatCell(col.key, values[col.key])),
    );

  const thead = h(
    "thead",
    { role: "rowgroup" },
    h(
      "tr",
      { role: "row" },
      ...columns.map((col) => h("th", { scope: "col", role: "columnheader" }, col.label)),
    ),
  );

  const tbody = h(
    "tbody",
    { role: "rowgroup" },
    ..._currentData.map((row) => {
      const displayRow =
        isHideSensitiveData() && row.maskedTenantId
          ? { ...row, tenantId: row.maskedTenantId }
          : row;
      return h(
        "tr",
        { role: "row", className: row.partial ? "partial-row" : "" },
        ...rowCells(displayRow),
      );
    }),
  );

  let tfoot = null;
  if (_currentData.length > 1) {
    const totals = {};
    for (const col of columns) {
      if (col.key === "date" || col.key === "tenantId" || col.key === "month") {
        totals[col.key] = "Total";
      } else {
        totals[col.key] = _currentData.reduce((sum, row) => sum + (row[col.key] || 0), 0);
      }
    }
    tfoot = h(
      "tfoot",
      { role: "rowgroup" },
      h("tr", { role: "row", className: "totals-row" }, ...rowCells(totals)),
    );
  }

  const table = h(
    "table",
    { role: "table", className: "detail-table usage-table" },
    thead,
    tbody,
    ...(tfoot ? [tfoot] : []),
  );
  _tableContainer.appendChild(table);
}

function formatCell(key, value) {
  if (value == null) {
    return "-";
  }
  if (key === "totalFileSizeBytes") {
    return formatFileSize(value);
  }
  if (key === "totalEstimatedCost") {
    return `$${Number(value).toFixed(4)}`;
  }
  if (typeof value === "number") {
    return value.toLocaleString();
  }
  return String(value);
}

export function _fillDailyGaps(month, days) {
  const year = parseInt(month.slice(0, 4), 10);
  const mo = parseInt(month.slice(5, 7), 10);
  const daysInMonth = new Date(year, mo, 0).getDate();

  const today = new Date();
  const isCurrentMonth = today.getFullYear() === year && today.getMonth() + 1 === mo;
  const lastDay = isCurrentMonth ? today.getDate() : daysInMonth;

  const byDate = {};
  for (const d of days) {
    byDate[d.date] = d;
  }

  const result = [];
  for (let day = 1; day <= lastDay; day++) {
    const date = `${month}-${String(day).padStart(2, "0")}`;
    result.push(
      byDate[date] || {
        date,
        totalRecords: 0,
        totalPagesReceived: 0,
        totalFileSizeBytes: 0,
        totalEstimatedCost: 0,
      },
    );
  }
  return result;
}

function downloadCsv() {
  if (!_currentData.length) {
    return;
  }

  const columns =
    _currentGranularity === "daily"
      ? ["date", "totalRecords", "totalPagesReceived", "totalFileSizeBytes", "totalEstimatedCost"]
      : _currentGranularity === "ytd"
        ? [
            "month",
            "totalRecords",
            "totalPagesReceived",
            "totalFileSizeBytes",
            "totalEstimatedCost",
          ]
        : [
            "tenantId",
            "totalRecords",
            "totalPagesReceived",
            "totalFileSizeBytes",
            "totalEstimatedCost",
          ];

  const header = columns.map((col) => `"${col}"`).join(",");
  const rows = _currentData.map((row) =>
    columns
      .map((col) => {
        const val = row[col] ?? "";
        return `"${String(val).replace(/"/g, '""')}"`;
      })
      .join(","),
  );
  const csv = [header, ...rows].join("\n");

  const blob = new Blob([csv], { type: "text/csv" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `usage-${_yearSelect.value}-${_currentGranularity === "ytd" ? "ytd" : _monthSelect.value}-${_currentGranularity}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}
