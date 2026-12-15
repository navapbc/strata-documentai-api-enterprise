import * as SettingsService from "../../services/settings.js";
import * as Toast from "../../components/toast.js";
import { tpl } from "../../utils/tpl.js";
import { createEmailListSection } from "./email_list_section.js";
import html from "./settings.html";

const tmpl = tpl(html);

let _root;
let _slackForm, _slackWebhookUrl, _slackStatus, _slackHint, _slackError;
let _testSlackBtn, _removeSlackBtn;

const _notificationEmails = createEmailListSection({
  listId: "notification-emails-list",
  statusId: "email-config-status",
  addFormId: "add-email-form",
  addInputId: "add-email-input",
  addErrorId: "add-email-error",
  testBtnId: "test-email-btn",
  label: "Notification emails",
  getEmails: SettingsService.getNotificationEmails,
  putEmails: (emails) => SettingsService.putNotificationEmails(emails),
  testEmails: SettingsService.testNotificationEmails,
});

const _digestEmails = createEmailListSection({
  listId: "digest-emails-list",
  statusId: "digest-config-status",
  addFormId: "add-digest-email-form",
  addInputId: "add-digest-email-input",
  addErrorId: "add-digest-email-error",
  testBtnId: "test-digest-btn",
  label: "Digest emails",
  getEmails: SettingsService.getUsageReportEmails,
  putEmails: (emails) => SettingsService.putUsageReportEmails(emails),
  testEmails: SettingsService.testUsageReportEmails,
});

export function mount(root) {
  _root = root;
  root.replaceChildren(tmpl());

  _notificationEmails.mount(root);
  _digestEmails.mount(root);

  _slackForm = root.querySelector("#slack-config-form");
  _slackWebhookUrl = root.querySelector("#slack-webhook-url");
  _slackStatus = root.querySelector("#slack-config-status");
  _slackHint = root.querySelector("#slack-config-hint");
  _slackError = root.querySelector("#slack-config-error");
  _testSlackBtn = root.querySelector("#test-slack-btn");
  _removeSlackBtn = root.querySelector("#remove-slack-btn");

  _slackForm.addEventListener("submit", handleSlackSave);
  _slackWebhookUrl.addEventListener("input", () => _slackError.classList.add("hidden"));
  _testSlackBtn.addEventListener("click", handleTestSlack);
  _removeSlackBtn.addEventListener("click", handleRemoveSlack);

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

async function loadSlackConfig() {
  try {
    renderSlackStatus(await SettingsService.getSlackConfig());
  } catch (_e) {
    setBadge(_slackStatus, "Unavailable", "danger");
    Toast.show("Failed to load Slack config", "error");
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
