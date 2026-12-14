import * as SettingsService from "../../services/settings.js";
import * as Toast from "../../components/toast.js";
import { h } from "../../utils/dom.js";
import { tpl } from "../../utils/tpl.js";
import html from "./settings.html";

const tmpl = tpl(html);

let _root;
let _list, _empty, _addForm, _addInput, _addError;
let _emails = [];

export function mount(root) {
  _root = root;
  root.replaceChildren(tmpl());

  _list = root.querySelector("#notification-emails-list");
  _empty = root.querySelector("#notification-emails-empty");
  _addForm = root.querySelector("#add-email-form");
  _addInput = root.querySelector("#add-email-input");
  _addError = root.querySelector("#add-email-error");

  _addForm.addEventListener("submit", handleAdd);

  load();
}

export function unmount(root) {
  root.replaceChildren();
}

async function load() {
  try {
    const data = await SettingsService.getNotificationEmails();
    _emails = data.emails || [];
    render();
  } catch (_e) {
    Toast.show("Failed to load notification emails", "error");
  }
}

function render() {
  _list.replaceChildren();
  if (_emails.length === 0) {
    _empty.classList.remove("hidden");
    return;
  }
  _empty.classList.add("hidden");
  for (const email of _emails) {
    const removeBtn = h("button", { className: "btn-icon btn-icon-danger", type: "button" }, "×");
    removeBtn.setAttribute("aria-label", `Remove ${email}`);
    removeBtn.addEventListener("click", () => handleRemove(email));
    _list.appendChild(h("li", { className: "email-list-item" }, h("span", null, email), removeBtn));
  }
}

async function handleAdd(e) {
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
  await save([..._emails, email]);
  _addInput.value = "";
}

async function handleRemove(email) {
  await save(_emails.filter((e) => e !== email));
}

async function save(emails) {
  try {
    const data = await SettingsService.putNotificationEmails(emails);
    _emails = data.emails || [];
    render();
    Toast.show("Notification emails saved");
  } catch (_e) {
    Toast.show("Failed to save notification emails", "error");
  }
}
