import * as Toast from "../../components/toast.js";
import { h } from "../../utils/dom.js";

function setBadge(el, text, variant) {
  el.textContent = text;
  for (const v of ["success", "muted", "danger"]) {
    el.classList.toggle(`badge-${v}`, v === variant);
  }
}

/**
 * Creates a self-contained email list section controller.
 *
 * @param {object} opts
 * @param {string} opts.listId
 * @param {string} opts.statusId
 * @param {string} opts.addFormId
 * @param {string} opts.addInputId
 * @param {string} opts.addErrorId
 * @param {string} opts.testBtnId
 * @param {string} opts.label        - e.g. "Notification emails" (used in toast messages)
 * @param {() => Promise<{emails: string[]}>} opts.getEmails
 * @param {(emails: string[]) => Promise<{emails: string[]}>} opts.putEmails
 * @param {() => Promise<void>} opts.testEmails
 */
export function createEmailListSection({
  listId,
  statusId,
  addFormId,
  addInputId,
  addErrorId,
  testBtnId,
  label,
  getEmails,
  putEmails,
  testEmails,
}) {
  let _list, _status, _addForm, _addInput, _addError, _testBtn;
  let _emails = [];

  function _setFormEnabled(enabled) {
    for (const el of _addForm.querySelectorAll("input, button")) {
      el.disabled = !enabled;
    }
  }

  function _renderStatus() {
    const count = _emails.length;
    setBadge(
      _status,
      count === 0 ? "Not configured" : `${count} ${count === 1 ? "recipient" : "recipients"}`,
      count === 0 ? "muted" : "success",
    );
  }

  function _render() {
    _list.replaceChildren();
    _list.setAttribute("aria-busy", "false");
    _setFormEnabled(true);
    _testBtn.disabled = _emails.length === 0;
    _renderStatus();
    for (const email of _emails) {
      const removeBtn = h("button", { className: "btn-icon btn-icon-danger", type: "button" }, "×");
      removeBtn.setAttribute("aria-label", `Remove ${email}`);
      removeBtn.addEventListener("click", () => _save(_emails.filter((e) => e !== email)));
      _list.appendChild(
        h("li", { className: "email-list-item" }, h("span", null, email), removeBtn),
      );
    }
  }

  async function _save(emails) {
    try {
      const data = await putEmails(emails);
      _emails = data.emails || [];
      _render();
      Toast.show(`${label} saved`);
    } catch (_e) {
      Toast.show(`Failed to save ${label.toLowerCase()}`, "error");
    }
  }

  async function _handleAdd(e) {
    e.preventDefault();
    _addError.classList.add("hidden");
    const email = _addInput.value.trim().toLowerCase();
    if (!email) {
      return;
    }
    if (_emails.includes(email)) {
      _addError.textContent = "That address is already in the list.";
      _addError.classList.remove("hidden");
      return;
    }
    await _save([..._emails, email]);
    _addInput.value = "";
  }

  async function _handleTest() {
    try {
      await testEmails();
      Toast.show("Test email sent");
    } catch (_e) {
      Toast.show(`Failed to send test ${label.toLowerCase()} email`, "error");
    }
  }

  return {
    mount(root) {
      _list = root.querySelector(`#${listId}`);
      _status = root.querySelector(`#${statusId}`);
      _addForm = root.querySelector(`#${addFormId}`);
      _addInput = root.querySelector(`#${addInputId}`);
      _addError = root.querySelector(`#${addErrorId}`);
      _testBtn = root.querySelector(`#${testBtnId}`);

      _addForm.addEventListener("submit", _handleAdd);
      _addInput.addEventListener("input", () => _addError.classList.add("hidden"));
      _testBtn.addEventListener("click", _handleTest);

      _setFormEnabled(false);
      _list.setAttribute("aria-busy", "true");
      _list.replaceChildren(h("li", { className: "email-list-loading" }, "Loading…"));

      getEmails()
        .then((data) => {
          _emails = data.emails || [];
          _render();
        })
        .catch(() => {
          _list.replaceChildren();
          _list.setAttribute("aria-busy", "false");
          setBadge(_status, "Unavailable", "danger");
          Toast.show(`Failed to load ${label.toLowerCase()}`, "error");
        });
    },
  };
}
