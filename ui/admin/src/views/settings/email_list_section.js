import { closeModal, openModal, setModalBusy } from "../../components/modal.js";
import * as Toast from "../../components/toast.js";
import * as Icons from "../../icons/icons.js";
import { h } from "../../utils/dom.js";
import { isHideSensitiveData } from "../../../../shared/utils/hide-sensitive-data.js";

function setBadge(el, text, variant) {
  el.textContent = text;
  for (const v of ["success", "muted", "danger"]) {
    el.classList.toggle(`badge-${v}`, v === variant);
  }
}

const MIN_SPINNER_MS = 500;

// Hide-sensitive-data mode (demos, screenshots): the API returns stable fake addresses, so the
// section is read-only. Adding, removing and test emails would act on real recipients.
const _readOnly = () => isHideSensitiveData();
const NotificationFields = {
  ACCESS_REQUEST: "sendAccessRequestNotifications",
  USAGE_REPORT: "sendUsageReportNotifications",
  DIGEST_FREQUENCY: "digestFrequency",
};

const DIGEST_FREQUENCIES = [
  { value: "daily", label: "Daily" },
  { value: "weekly", label: "Weekly" },
  { value: "monthly", label: "Monthly" },
];

const DAYS_OF_WEEK = [
  { value: 0, label: "Monday" },
  { value: 1, label: "Tuesday" },
  { value: 2, label: "Wednesday" },
  { value: 3, label: "Thursday" },
  { value: 4, label: "Friday" },
  { value: 5, label: "Saturday" },
  { value: 6, label: "Sunday" },
];

function _toggle(id, label, checked, onChange) {
  const cb = h("input", { type: "checkbox", id });
  // Set as a property: h() uses setAttribute, and checked="false" still renders as checked.
  cb.checked = Boolean(checked);
  cb.setAttribute("aria-label", label);
  cb.addEventListener("change", () => onChange(cb.checked));
  return h("label", { className: "toggle-switch" }, cb, h("span", { className: "toggle-track" }));
}

/**
 * Creates the notification recipients section controller.
 *
 * @param {object} opts
 * @param {string} opts.tableId
 * @param {string} opts.statusId
 * @param {string} opts.addFormId
 * @param {string} opts.addInputId
 * @param {string} opts.addErrorId
 * @param {() => Promise<object[]>} opts.listRecipients
 * @param {(data: object) => Promise<object>} opts.createRecipient
 * @param {(id: string, data: object) => Promise<object>} opts.updateRecipient
 * @param {(id: string) => Promise<void>} opts.deleteRecipient
 * @param {(id: string) => Promise<object>} opts.testRecipient
 */
export function createRecipientsSection({
  tableId,
  statusId,
  addFormId,
  addInputId,
  addErrorId,
  listRecipients,
  createRecipient,
  updateRecipient,
  deleteRecipient,
  testRecipient,
}) {
  let _tbody, _status, _addForm, _addInput, _addError;
  let _removeModal, _removeEmail, _removeError, _removeCancel, _removeConfirm;
  let _pendingRemove = null;
  let _testModal, _testTitle, _testMessage, _testCancel, _testSend, _testClose;
  let _pendingTest = null;
  let _recipients = [];

  function _setFormEnabled(enabled) {
    for (const el of _addForm.querySelectorAll("input, button")) {
      el.disabled = !enabled;
    }
  }

  function _renderStatus() {
    const count = _recipients.length;
    setBadge(
      _status,
      count === 0 ? "Not configured" : `${count} ${count === 1 ? "recipient" : "recipients"}`,
      count === 0 ? "muted" : "success",
    );
  }

  // One preference toggle. While the update runs the switch is swapped for the spinner (same
  // pattern as the blueprints toggles); on success the row flashes, on failure it reverts.
  function _prefToggle(recipient, inputId, label, field, onSaved) {
    const { id, email } = recipient;
    const toggle = _toggle(inputId, label, recipient[field], async (checked) => {
      const input = toggle.querySelector("input");
      const cell = toggle.parentElement;
      const row = cell?.closest("tr");
      cell?.replaceChildren(h("div", { className: "toggle-spinner" }));
      try {
        const current = _recipients.find((r) => r.id === id) ?? recipient;
        // Hold the spinner for at least 500ms so a fast save doesn't flicker (as blueprints does).
        const [updated] = await Promise.all([
          updateRecipient(id, {
            email,
            sendAccessRequestNotifications: current.sendAccessRequestNotifications ?? false,
            sendUsageReportNotifications: current.sendUsageReportNotifications ?? false,
            digestFrequency: current.digestFrequency ?? "daily",
            digestDay: current.digestDay ?? null,
            [field]: checked,
          }),
          new Promise((r) => setTimeout(r, MIN_SPINNER_MS)),
        ]);
        _recipients = _recipients.map((r) => (r.id === id ? updated : r));
        onSaved?.(updated);
        if (row) {
          row.classList.remove("saved");
          void row.offsetWidth;
          row.classList.add("saved");
        }
      } catch (_e) {
        input.checked = !checked;
        Toast.show("Failed to update recipient", "error");
      } finally {
        cell?.replaceChildren(toggle);
      }
    });
    if (_readOnly()) {
      toggle.querySelector("input").disabled = true;
    }
    return toggle;
  }

  function _frequencySelect(recipient) {
    const { id, email } = recipient;
    const digestOn = Boolean(recipient[NotificationFields.USAGE_REPORT]) && !_readOnly();

    const freqSel = h("select", {
      className: "frequency-select",
      "aria-label": `Digest frequency for ${email}`,
    });
    for (const { value, label } of DIGEST_FREQUENCIES) {
      const opt = h("option", { value }, label);
      if (value === (recipient.digestFrequency ?? "daily")) {
        opt.selected = true;
      }
      freqSel.appendChild(opt);
    }

    const daySel = h("select", {
      className: "frequency-day-select",
      "aria-label": `Digest day for ${email}`,
    });
    for (const { value, label } of DAYS_OF_WEEK) {
      const opt = h("option", { value: String(value) }, label);
      if (value === (recipient.digestDay ?? 0)) {
        opt.selected = true;
      }
      daySel.appendChild(opt);
    }
    daySel.classList.toggle("hidden", (recipient.digestFrequency ?? "daily") !== "weekly");
    freqSel.disabled = !digestOn;
    daySel.disabled = !digestOn;

    async function _save() {
      const newFrequency = freqSel.value;
      const newDay = newFrequency === "weekly" ? Number(daySel.value) : null;
      const current = _recipients.find((r) => r.id === id) ?? recipient;
      const prevFrequency = current.digestFrequency ?? "daily";
      const prevDay = current.digestDay ?? null;
      try {
        const updated = await updateRecipient(id, {
          email,
          sendAccessRequestNotifications: current.sendAccessRequestNotifications ?? false,
          sendUsageReportNotifications: current.sendUsageReportNotifications ?? false,
          digestFrequency: newFrequency,
          digestDay: newDay,
        });
        _recipients = _recipients.map((r) => (r.id === id ? updated : r));
        const row = freqSel.closest("tr");
        if (row) {
          row.classList.remove("saved");
          void row.offsetWidth;
          row.classList.add("saved");
        }
        Toast.show("Digest frequency saved");
      } catch (_e) {
        freqSel.value = prevFrequency;
        if (prevDay !== null) {
          daySel.value = String(prevDay);
        }
        daySel.classList.toggle("hidden", prevFrequency !== "weekly");
        Toast.show("Failed to update recipient", "error");
      }
    }

    freqSel.addEventListener("change", () => {
      daySel.classList.toggle("hidden", freqSel.value !== "weekly");
      _save();
    });
    daySel.addEventListener("change", _save);

    const setEnabled = (enabled) => {
      freqSel.disabled = !enabled || _readOnly();
      daySel.disabled = !enabled || _readOnly();
    };
    return { selects: [freqSel, daySel], setEnabled };
  }

  function _renderRow(recipient) {
    const { id, email } = recipient;

    const accessCb = _prefToggle(
      recipient,
      `access-${id}`,
      "User signup",
      NotificationFields.ACCESS_REQUEST,
    );
    const freq = _frequencySelect(recipient);
    const digestCb = _prefToggle(
      recipient,
      `digest-${id}`,
      "Usage digest",
      NotificationFields.USAGE_REPORT,
      (updated) => freq.setEnabled(Boolean(updated[NotificationFields.USAGE_REPORT])),
    );

    const testBtn = h("button", {
      type: "button",
      className: "btn-icon",
      title: "Send test email",
    });
    // eslint-disable-next-line no-unsanitized/property -- Icons values are hardcoded trusted constants
    testBtn.innerHTML = Icons.send;
    testBtn.setAttribute("aria-label", `Send test email to ${email}`);
    testBtn.addEventListener("click", () => _openTestModal(recipient));

    const removeBtn = h("button", {
      type: "button",
      className: "btn-icon btn-icon-danger",
      title: "Remove",
    });
    // eslint-disable-next-line no-unsanitized/property -- Icons values are hardcoded trusted constants
    removeBtn.innerHTML = Icons.xMark;
    removeBtn.setAttribute("aria-label", `Remove ${email}`);
    removeBtn.addEventListener("click", () => _openRemoveModal(recipient));

    return h(
      "tr",
      { dataset: { id } },
      h("td", null, email),
      h("td", { className: "col-checkbox" }, accessCb),
      h(
        "td",
        { className: "col-digest" },
        h(
          "div",
          { className: "digest-cell" },
          h("div", { className: "digest-toggle" }, digestCb),
          ...freq.selects,
        ),
      ),
      h("td", { className: "col-actions" }, ...(_readOnly() ? [] : [testBtn, removeBtn])),
    );
  }

  function _setTestStep(step) {
    const confirming = step === "confirm";
    _testCancel.classList.toggle("hidden", !confirming);
    _testSend.classList.toggle("hidden", !confirming);
    _testClose.classList.toggle("hidden", confirming);
  }

  function _openTestModal(recipient) {
    _pendingTest = recipient;
    _testTitle.textContent = "Send test email?";
    _testMessage.textContent = `This will send a test email to ${recipient.email}.`;
    _setTestStep("confirm");
    openModal(_testModal);
  }

  function _closeTestModal() {
    closeModal(_testModal);
    _pendingTest = null;
  }

  async function _handleSendTest() {
    if (!_pendingTest) {
      return;
    }
    const { id, email } = _pendingTest;
    setModalBusy(_testSend, _testCancel, true, "Sending…");
    try {
      await testRecipient(id);
      _testTitle.textContent = "Test email sent";
      _testMessage.textContent = `A test email was sent to ${email}.`;
    } catch (_e) {
      _testTitle.textContent = "Test email failed";
      _testMessage.textContent = `Could not send a test email to ${email}.`;
    } finally {
      setModalBusy(_testSend, _testCancel, false);
    }
    _setTestStep("result");
    _testClose.focus();
  }

  function _openRemoveModal(recipient) {
    _pendingRemove = recipient;
    _removeEmail.textContent = recipient.email;
    _removeError.classList.add("hidden");
    openModal(_removeModal);
  }

  function _closeRemoveModal() {
    closeModal(_removeModal);
    _pendingRemove = null;
  }

  async function _handleRemove() {
    if (!_pendingRemove) {
      return;
    }
    const { id, email } = _pendingRemove;
    _removeError.classList.add("hidden");
    setModalBusy(_removeConfirm, _removeCancel, true, "Removing…");
    try {
      await deleteRecipient(id);
      _recipients = _recipients.filter((r) => r.id !== id);
      _render();
      _closeRemoveModal();
      Toast.show(`${email} removed`);
    } catch (_e) {
      _removeError.textContent = "Failed to remove recipient.";
      _removeError.classList.remove("hidden");
    } finally {
      setModalBusy(_removeConfirm, _removeCancel, false);
    }
  }

  function _render() {
    // A DynamoDB scan has no stable order, so sort here; this also slots new rows in place.
    const sorted = [..._recipients].sort((a, b) => a.email.localeCompare(b.email));
    _tbody.replaceChildren(...sorted.map(_renderRow));
    _renderStatus();
  }

  async function _handleAdd(e) {
    e.preventDefault();
    _addError.classList.add("hidden");
    const email = _addInput.value.trim().toLowerCase();
    if (!email) {
      _addError.textContent = "Enter an email address.";
      _addError.classList.remove("hidden");
      return;
    }

    _setFormEnabled(false);
    try {
      const created = await createRecipient({ email });
      _recipients = [..._recipients, created];
      _render();
      _addInput.value = "";
      Toast.show(`${email} added`);
    } catch (err) {
      const status = err?.response?.status ?? err?.status;
      _addError.textContent =
        status === 409
          ? "That address is already in the list."
          : status === 422
            ? "Invalid email address."
            : "Failed to add recipient.";
      _addError.classList.remove("hidden");
    } finally {
      _setFormEnabled(true);
    }
  }

  return {
    mount(root) {
      _tbody = root.querySelector(`#${tableId}`);
      _status = root.querySelector(`#${statusId}`);
      _addForm = root.querySelector(`#${addFormId}`);
      _addInput = root.querySelector(`#${addInputId}`);
      _addError = root.querySelector(`#${addErrorId}`);

      _removeModal = root.querySelector("#remove-recipient-modal");
      _removeEmail = root.querySelector("#remove-recipient-email");
      _removeError = root.querySelector("#remove-recipient-error");
      _removeCancel = root.querySelector("#remove-recipient-cancel");
      _removeConfirm = root.querySelector("#remove-recipient-confirm");
      _testModal = root.querySelector("#test-recipient-modal");
      _testTitle = root.querySelector("#test-recipient-title");
      _testMessage = root.querySelector("#test-recipient-message");
      _testCancel = root.querySelector("#test-recipient-cancel");
      _testSend = root.querySelector("#test-recipient-send");
      _testClose = root.querySelector("#test-recipient-close");
      _testCancel.addEventListener("click", _closeTestModal);
      _testSend.addEventListener("click", _handleSendTest);
      _testClose.addEventListener("click", _closeTestModal);
      _removeCancel.addEventListener("click", _closeRemoveModal);
      _removeConfirm.addEventListener("click", _handleRemove);

      _addForm.classList.toggle("hidden", _readOnly());
      _addForm.addEventListener("submit", _handleAdd);
      _addInput.addEventListener("input", () => _addError.classList.add("hidden"));

      _setFormEnabled(false);
      setBadge(_status, "Loading…", "muted");

      listRecipients()
        .then((data) => {
          _recipients = data;
          _render();
          _setFormEnabled(true);
        })
        .catch(() => {
          setBadge(_status, "Unavailable", "danger");
          Toast.show("Failed to load notification recipients", "error");
        });
    },
  };
}
