/**
 * Field search pane - searches across all blueprint fields.
 * Results show fields with rule toggles (same as editor), grouped by doc type.
 * Editable when a tenant is selected.
 */
import * as Store from "../state/blueprint-store.js";
import * as RulesService from "../services/rules.js";
import * as TenantContext from "../state/tenant-context.js";
import * as Toast from "../components/toast.js";
import { h } from "../utils/dom.js";

let _root = null;
let _unsub = null;
let _input = null;
let _results = null;
let _timeout = null;
let _searchRules = {}; // { docType: { fieldName: "required"|"optional"|"excluded" } }
let _dirty = false;

export function mount(root) {
  _root = root;
  root.innerHTML = `<input type="text" id="bp-field-search" placeholder="Search fields...">`;

  _input = root.querySelector("#bp-field-search");
  _results = document.querySelector("#bp-search-results");

  _input.addEventListener("input", () => {
    clearTimeout(_timeout);
    _timeout = setTimeout(() => search(_input.value.trim()), 200);
  });

  _unsub = Store.subscribe((state) => {
    if (state.activeDocType && _input && _input.value) {
      _input.value = "";
      _results.replaceChildren();
      _dirty = false;
      _searchRules = {};
      const editor = document.querySelector("#extraction-rule-editor-pane");
      if (editor) {
        editor.classList.remove("hidden");
      }
    }
  });

  return unmount;
}

function unmount() {
  if (_unsub) {
    _unsub();
    _unsub = null;
  }
  if (_root) {
    _root.replaceChildren();
  }
}

function rulesForDocType(docType) {
  const { allRules = [] } = Store.get();
  const docRule = allRules.find((r) => (r.documentType || r.document_type) === docType);
  const rules = {};
  for (const f of docRule?.requiredFields || docRule?.required_fields || []) {
    rules[f] = "required";
  }
  for (const f of docRule?.optionalFields || docRule?.optional_fields || []) {
    rules[f] = "optional";
  }
  return rules;
}

function search(query) {
  const editor = document.querySelector("#extraction-rule-editor-pane");
  if (!query) {
    _results.innerHTML = "";
    _dirty = false;
    _searchRules = {};
    const actionsEl = document.querySelector("#bp-search-actions");
    if (actionsEl) {
      actionsEl.style.display = "none";
    }
    if (editor) {
      editor.classList.remove("hidden");
    }
    return;
  }

  const { schemas, activeDocType } = Store.get();
  const matches = [];

  const searchScope = activeDocType
    ? Object.entries(schemas).filter(([dt]) => dt === activeDocType)
    : Object.entries(schemas);

  for (const [docType, fields] of searchScope) {
    for (const field of fields) {
      if (field.name.toLowerCase().includes(query.toLowerCase())) {
        matches.push({ docType, field });
      }
    }
  }

  if (editor) {
    editor.classList.add("hidden");
  }

  if (matches.length === 0) {
    _results.replaceChildren(h("p", { className: "empty-state" }, "No fields found."));
    return;
  }

  // Group by docType
  const grouped = {};
  for (const m of matches) {
    if (!grouped[m.docType]) {
      grouped[m.docType] = [];
    }
    grouped[m.docType].push(m.field);
  }

  renderResults(grouped);
}

function renderResults(grouped) {
  const tenantId = TenantContext.getTenantId();
  _searchRules = {};
  _dirty = false;

  for (const docType of Object.keys(grouped)) {
    _searchRules[docType] = rulesForDocType(docType);
  }

  _results.replaceChildren();

  // Use screen-level Save/Discard buttons
  const actionsEl = document.querySelector("#bp-search-actions");
  const saveBtn = document.querySelector("#bp-save-btn");
  const discardBtn = document.querySelector("#bp-discard-btn");

  if (saveBtn) {
    saveBtn.disabled = true;
    saveBtn.textContent = "Save Changes";
    saveBtn.onclick = async () => {
      await saveAllRules();
      saveBtn.disabled = true;
      if (actionsEl) {
        actionsEl.style.display = "none";
      }
      _dirty = false;
      Toast.show("Rules saved");
    };
  }

  if (discardBtn) {
    discardBtn.onclick = () => {
      search(_input.value.trim());
      Toast.show("Changes discarded");
    };
  }

  if (actionsEl) {
    actionsEl.style.display = "none";
  }

  function markDirty() {
    _dirty = true;
    if (actionsEl) {
      actionsEl.style.display = "flex";
    }
    if (saveBtn) {
      saveBtn.disabled = false;
    }
    if (discardBtn) {
      discardBtn.classList.remove("hidden");
    }
  }

  for (const [docType, fields] of Object.entries(grouped)) {
    const group = h(
      "div",
      { className: "search-group" },
      h("div", { className: "search-group-header" }, docType),
    );

    for (const field of fields) {
      const fieldState = (_searchRules[docType] || {})[field.name] || "optional";
      const radioName = `search-${docType}-${field.name}`;
      const editable = !!tenantId;

      function makeToggle(value, label, cls) {
        const input = h("input", { type: "radio", name: radioName, value });
        if (editable && fieldState === value) {
          input.checked = true;
        }
        if (!editable) {
          input.disabled = true;
        }
        input.addEventListener("change", () => {
          if (!_searchRules[docType]) {
            _searchRules[docType] = {};
          }
          if (value === "excluded") {
            delete _searchRules[docType][field.name];
          } else {
            _searchRules[docType][field.name] = value;
          }
          markDirty();
        });
        return h(
          "label",
          { className: "toggle-label" },
          input,
          h("span", { className: `toggle-badge ${cls}` }, label),
        );
      }

      const row = h(
        "div",
        { className: "field-row" },
        h(
          "div",
          { className: "field-info" },
          h("span", { className: "field-name" }, field.name),
          h("span", { className: "field-type" }, field.type || "string"),
        ),
        h(
          "div",
          { className: "field-toggles" },
          makeToggle("required", "Required", "toggle-required"),
          makeToggle("optional", "Optional", "toggle-optional"),
          makeToggle("excluded", "Excluded", "toggle-excluded"),
        ),
      );
      group.appendChild(row);
    }

    _results.appendChild(group);
  }
}

async function saveAllRules() {
  const tenantId = TenantContext.getTenantId();
  if (!tenantId) {
    return;
  }

  for (const [docType, rules] of Object.entries(_searchRules)) {
    const requiredFields = [];
    const optionalFields = [];
    for (const [field, rule] of Object.entries(rules)) {
      if (rule === "required") {
        requiredFields.push(field);
      } else if (rule === "optional") {
        optionalFields.push(field);
      }
    }
    try {
      await RulesService.put(tenantId, docType, requiredFields, optionalFields);
    } catch (e) {
      Toast.show(`Failed to save ${docType}: ${e.message}`, "error");
    }
  }
}
