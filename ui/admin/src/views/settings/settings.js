import * as SettingsService from "../../services/settings.js";
import * as Toast from "../../components/toast.js";
import { h } from "../../utils/dom.js";
import { tpl } from "../../utils/tpl.js";
import html from "./settings.html";

const tmpl = tpl(html);

let _root;
let _list, _emailStatus, _addForm, _addInput, _addError;
let _emails = [];
let _slackForm, _slackWebhookUrl, _slackStatus, _slackHint, _slackError;
let _testEmailBtn, _testSlackBtn, _removeSlackBtn;

export function mount(root) {
  _root = root;
  root.replaceChildren(tmpl());

  _list = root.querySelector("#notification-emails-list");
  _emailStatus = root.querySelector("#email-config-status");
  _addForm = root.querySelector("#add-email-form");
  _addInput = root.querySelector("#add-email-input");
  _addError = root.querySelector("#add-email-error");

  _addForm.addEventListener("submit", handleAdd);
  // Saving replaces the whole list, so adding is locked until the current list has loaded.
  setAddFormEnabled(false);
  _list.setAttribute("aria-busy", "true");
  _list.replaceChildren(h("li", { className: "email-list-loading" }, "Loading…"));
  _addInput.addEventListener("input", () => _addError.classList.add("hidden"));

  _slackForm = root.querySelector("#slack-config-form");
  _slackWebhookUrl = root.querySelector("#slack-webhook-url");
  _slackStatus = root.querySelector("#slack-config-status");
  _slackHint = root.querySelector("#slack-config-hint");
  _slackError = root.querySelector("#slack-config-error");

  _slackForm.addEventListener("submit", handleSlackSave);
  _slackWebhookUrl.addEventListener("input", () => _slackError.classList.add("hidden"));

  _testEmailBtn = root.querySelector("#test-email-btn");
  _testSlackBtn = root.querySelector("#test-slack-btn");
  _testEmailBtn.addEventListener("click", handleTestEmail);
  _testSlackBtn.addEventListener("click", handleTestSlack);
  _removeSlackBtn = root.querySelector("#remove-slack-btn");
  _removeSlackBtn.addEventListener("click", handleRemoveSlack);

  load();
  loadSlackConfig();
}

export function unmount(root) {
  root.replaceChildren();
}

function setBadge(el, text, variant) {
  el.textContent = text;
  for (const v of ["success", "muted", "danger"]) {
    el.classList.toggle(`badge-${v}`, v === variant);
  }
}

function setAddFormEnabled(enabled) {
  for (const el of _addForm.querySelectorAll("input, button")) {
    el.disabled = !enabled;
  }
}

async function load() {
  try {
    const data = await SettingsService.getNotificationEmails();
    _emails = data.emails || [];
    render();
  } catch (_e) {
    _list.replaceChildren();
    _list.setAttribute("aria-busy", "false");
    setBadge(_emailStatus, "Unavailable", "danger");
    Toast.show("Failed to load notification emails", "error");
  }
}

function renderEmailStatus() {
  const count = _emails.length;
  if (count === 0) {
    setBadge(_emailStatus, "Not configured", "muted");
  } else {
    setBadge(_emailStatus, `${count} ${count === 1 ? "recipient" : "recipients"}`, "success");
  }
}

function render() {
  _list.replaceChildren();
  _list.setAttribute("aria-busy", "false");
  setAddFormEnabled(true);
  _testEmailBtn.disabled = _emails.length === 0;
  renderEmailStatus();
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

async function handleTestEmail() {
  try {
    await SettingsService.testNotificationEmails();
    Toast.show("Test email sent");
  } catch (_e) {
    Toast.show("Failed to send test email", "error");
  }
}

async function handleTestSlack() {
  try {
    await SettingsService.testSlackConfig();
    Toast.show("Test Slack message sent");
  } catch (_e) {
    Toast.show("Failed to send test Slack message", "error");
  }
}

function renderSlackStatus(config) {
  const configured = Boolean(config.configured);
  setBadge(
    _slackStatus,
    configured ? "Connected" : "Not configured",
    configured ? "success" : "muted",
  );
  _slackHint.textContent = config.webhook_hint || "";
  _slackHint.classList.toggle("hidden", !config.webhook_hint);
  _testSlackBtn.disabled = !configured;
  _removeSlackBtn.classList.toggle("hidden", !configured);
}

async function handleRemoveSlack() {
  if (!window.confirm("Remove the Slack webhook? Notifications to Slack will stop.")) {
    return;
  }
  try {
    renderSlackStatus(await SettingsService.deleteSlackConfig());
    Toast.show("Slack webhook removed");
  } catch (_e) {
    Toast.show("Failed to remove Slack webhook", "error");
  }
}

async function loadSlackConfig() {
  try {
    renderSlackStatus(await SettingsService.getSlackConfig());
  } catch (_e) {
    setBadge(_slackStatus, "Unavailable", "danger");
    Toast.show("Failed to load Slack config", "error");
  }
}

async function handleSlackSave(e) {
  e.preventDefault();
  _slackError.classList.add("hidden");
  const webhook_url = _slackWebhookUrl.value.trim();

  if (!webhook_url.startsWith("https://hooks.slack.com/")) {
    _slackError.textContent = "Enter a Slack webhook URL starting with https://hooks.slack.com/.";
    _slackError.classList.remove("hidden");
    return;
  }

  try {
    renderSlackStatus(await SettingsService.putSlackConfig({ webhook_url }));
    _slackWebhookUrl.value = "";
    Toast.show("Slack config saved");
  } catch (_e) {
    Toast.show("Failed to save Slack config", "error");
  }
}
