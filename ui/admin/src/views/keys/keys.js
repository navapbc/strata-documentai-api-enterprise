import * as Helpers from "../../utils/helpers.js";
import * as KeysService from "../../services/keys.js";
import * as TenantContext from "../../state/tenant-context.js";
import { isHideSensitiveData, MASKED_VALUE } from "../../../../shared/utils/hide-sensitive-data.js";
import { openModal, closeModal } from "../../components/modal.js";
import { h, iconBtn } from "../../utils/dom.js";
import { tpl } from "../../utils/tpl.js";
import * as Toast from "../../components/toast.js";
import { TableView } from "../../components/table-view.js";
import html from "./keys.html";

const tmpl = tpl(html);

let _root, _tableView, _createKeyBtn;
let _keyCreatedModal, _newKeyValue, _copyKeyBtn, _closeCreated;
let _createModal, _createForm, _cancelCreate;
let _revokeModal, _revokeKeyPrefix, _cancelRevoke, _confirmRevoke;
let _pendingRevokeKey = null;
let _showInactiveToggle;
let _tenantUnsub = null;
let _allKeys = [];
let _searchInput = null;
let _emailFilter = null;

export function mount(root) {
  _root = root;
  root.replaceChildren(tmpl());

  _showInactiveToggle = h("input", { type: "checkbox", id: "show-inactive-keys" });
  _createKeyBtn = h("button", { className: "btn-primary" }, "Create Key");
  const label = h(
    "label",
    { className: "inline-checkbox" },
    _showInactiveToggle,
    document.createTextNode(" Show revoked"),
  );
  Helpers.setViewActions(label, ...(isHideSensitiveData() ? [] : [_createKeyBtn]));

  _tableView = new TableView(
    root.querySelector("#keys-table"),
    root.querySelector("#keys-tbody"),
    root.querySelector("#no-keys"),
    renderRow,
  ).bindSortHeaders(root.querySelector("thead"));

  _createModal = root.querySelector("#create-modal");
  _createForm = root.querySelector("#create-form");
  _cancelCreate = root.querySelector("#cancel-create");
  _keyCreatedModal = root.querySelector("#key-created-modal");
  _newKeyValue = root.querySelector("#new-key-value");
  _copyKeyBtn = root.querySelector("#copy-key-btn");
  _closeCreated = root.querySelector("#close-created");
  _revokeModal = root.querySelector("#revoke-modal");
  _revokeKeyPrefix = root.querySelector("#revoke-key-prefix");
  _cancelRevoke = root.querySelector("#cancel-revoke");
  _confirmRevoke = root.querySelector("#confirm-revoke");

  _createKeyBtn.addEventListener("click", openCreateModal);
  _cancelCreate.addEventListener("click", () => closeModal(_createModal));
  _createForm.addEventListener("submit", handleCreate);
  _copyKeyBtn.addEventListener("click", copyKey);
  _closeCreated.addEventListener("click", () => closeModal(_keyCreatedModal));
  _cancelRevoke.addEventListener("click", closeRevokeModal);
  _confirmRevoke.addEventListener("click", handleConfirmRevoke);
  _showInactiveToggle.addEventListener("change", () => load());
  _tenantUnsub = TenantContext.onChange(() => load());
  TenantContext.mountSelect(root.querySelector("#tenant-select"));
  _searchInput = root.querySelector("#keys-search");
  _emailFilter = root.querySelector("#keys-email-filter");
  _searchInput.addEventListener("input", applyFilters);
  _emailFilter.addEventListener("input", applyFilters);

  load();
}

export function unmount(root) {
  if (_tenantUnsub) {
    _tenantUnsub();
    _tenantUnsub = null;
  }
  const tenantSelect = root.querySelector("#tenant-select");
  if (tenantSelect) {
    TenantContext.unmountSelect(tenantSelect);
  }
  _tableView.unbind();
  root.replaceChildren();
}

function openRevokeModal(key) {
  _pendingRevokeKey = key.keyPrefix;
  _revokeKeyPrefix.textContent = key.keyPrefix;
  const nameEl = _revokeModal.querySelector("#revoke-key-name");
  const tenantEl = _revokeModal.querySelector("#revoke-key-tenant");
  const envEl = _revokeModal.querySelector("#revoke-key-env");
  if (nameEl) {
    nameEl.textContent = key.apiKeyName || "-";
  }
  if (tenantEl) {
    tenantEl.textContent = key.maskedTenantId ?? key.tenantId ?? "-";
  }
  if (envEl) {
    envEl.textContent = key.environment || "-";
  }
  openModal(_revokeModal);
}

function closeRevokeModal() {
  _pendingRevokeKey = null;
  closeModal(_revokeModal);
}

async function handleConfirmRevoke() {
  if (!_pendingRevokeKey) {
    return;
  }
  const keyPrefix = _pendingRevokeKey;
  closeRevokeModal();
  try {
    await KeysService.revoke(keyPrefix);
    Toast.show("API key revoked");
    await load();
  } catch (e) {
    Toast.show(`Failed to revoke: ${e.message}`, "error");
  }
}

async function openCreateModal() {
  openModal(_createModal);
  await TenantContext.refresh();
  const tenantSelect = _root.querySelector("#key-tenant");
  tenantSelect.innerHTML = '<option value="">\u2014 Select tenant \u2014</option>';
  for (const { value, label } of TenantContext.getOptions()) {
    const opt = document.createElement("option");
    opt.value = value;
    opt.textContent = label;
    tenantSelect.appendChild(opt);
  }
  _root.querySelector("#api-key-name").value = "";
  _root.querySelector("#client-environment").value = "dev";
  _root.querySelector("#client-email").value = "";
}

async function handleCreate(e) {
  e.preventDefault();
  const tenantId = _root.querySelector("#key-tenant").value.trim();
  const apiKeyName = _root.querySelector("#api-key-name").value.trim();
  const environment = _root.querySelector("#client-environment").value.trim() || "dev";
  const emailAddress = _root.querySelector("#client-email").value.trim() || undefined;
  try {
    const result = await KeysService.create(
      apiKeyName,
      environment,
      undefined,
      emailAddress,
      tenantId,
    );
    closeModal(_createModal);
    _newKeyValue.textContent = result.apiKey || "-";
    openModal(_keyCreatedModal);
    Toast.show("API key created");
    await load();
  } catch (err) {
    Toast.show(`Failed to create key: ${err.message}`, "error");
  }
}

function copyKey() {
  navigator.clipboard.writeText(_newKeyValue.textContent);
  _copyKeyBtn.textContent = "Copied!";
  setTimeout(() => (_copyKeyBtn.textContent = "Copy"), 2000);
}

function renderRow(key) {
  const isActive = key.isActive !== false;
  const presented = isHideSensitiveData();
  const actionEl = isActive && !presented ? iconBtn("discard", "Revoke", "btn-icon-danger") : null;
  const tr = h(
    "tr",
    isActive ? null : { className: "row-inactive" },
    h("td", { className: "cell-id" }, key.maskedTenantId ?? key.tenantId ?? "-"),
    h("td", null, presented ? MASKED_VALUE : (key.apiKeyName ?? "-")),
    h("td", null, key.emailAddress ?? "-"),
    h("td", null, key.environment || "-"),
    h(
      "td",
      null,
      h("span", null, presented ? MASKED_VALUE : key.keyPrefix ? key.keyPrefix + "…" : "-"),
    ),
    h(
      "td",
      { title: key.lastUsed ? Helpers.formatDateTime(key.lastUsed) : "" },
      key.lastUsed ? Helpers.relativeTime(key.lastUsed) : "-",
    ),
    h(
      "td",
      null,
      h(
        "span",
        { className: isActive ? "badge badge-active" : "badge badge-revoked" },
        isActive ? "Active" : "Revoked",
      ),
    ),
    h("td", null, actionEl),
  );
  if (isActive && !presented) {
    actionEl.addEventListener("click", () => openRevokeModal(key));
  }
  return tr;
}

export async function load() {
  _tableView.showLoading();
  try {
    const includeInactive = _showInactiveToggle?.checked || false;
    const tenantId = TenantContext.getTenantId();
    const data = await KeysService.list({ includeInactive, tenantId });
    _allKeys = data.keys || [];
    applyFilters();
  } catch (e) {
    _tableView.showError(e.message);
  }
}

function applyFilters() {
  const q = _searchInput?.value.trim().toLowerCase();
  const email = _emailFilter?.value.trim().toLowerCase();
  let filtered = _allKeys;
  if (q) {
    filtered = filtered.filter(
      (k) =>
        k.tenantId?.toLowerCase().includes(q) ||
        k.apiKeyName?.toLowerCase().includes(q) ||
        k.environment?.toLowerCase().includes(q) ||
        k.keyPrefix?.toLowerCase().includes(q),
    );
  }
  if (email) {
    filtered = filtered.filter((k) => k.emailAddress?.toLowerCase().includes(email));
  }
  filtered = [...filtered].sort((a, b) => (b.isActive !== false) - (a.isActive !== false));
  _tableView.setRows(filtered);
}
