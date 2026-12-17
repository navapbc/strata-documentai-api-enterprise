import * as SettingsService from "../../services/settings.js";
import { closeModal, openModal, setModalBusy } from "../../components/modal.js";
import * as Toast from "../../components/toast.js";
import { tpl } from "../../utils/tpl.js";
import { createDigestScheduleSection } from "./digest_schedule_section.js";
import { createRecipientsSection } from "./email_list_section.js";
import html from "./settings.html";

const tmpl = tpl(html);

let _root;
let _slackForm, _slackWebhookUrl, _slackStatus, _slackHint, _slackError;
let _testSlackBtn, _removeSlackBtn;
let _slackModal, _slackModalError, _slackModalCancel, _slackModalConfirm;

const _recipients = createRecipientsSection({
  tableId: "recipients-tbody",
  statusId: "recipients-status",
  addFormId: "add-recipient-form",
  addInputId: "add-recipient-input",
  addErrorId: "add-recipient-error",
  listRecipients: SettingsService.listRecipients,
  createRecipient: SettingsService.createRecipient,
  updateRecipient: SettingsService.updateRecipient,
  deleteRecipient: SettingsService.deleteRecipient,
  testRecipient: SettingsService.testRecipient,
});

const _digestSchedule = createDigestScheduleSection({
  getSchedule: SettingsService.getDigestSchedule,
  putSchedule: SettingsService.putDigestSchedule,
});

export function mount(root) {
  _root = root;
  root.replaceChildren(tmpl());

  _recipients.mount(root);
  _digestSchedule.mount(root);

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
  _removeSlackBtn.addEventListener("click", openRemoveSlackModal);

  _slackModal = root.querySelector("#remove-slack-modal");
  _slackModalError = root.querySelector("#remove-slack-error");
  _slackModalCancel = root.querySelector("#remove-slack-cancel");
  _slackModalConfirm = root.querySelector("#remove-slack-confirm");
  _slackModalCancel.addEventListener("click", closeRemoveSlackModal);
  _slackModalConfirm.addEventListener("click", handleRemoveSlack);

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

function openRemoveSlackModal() {
  _slackModalError.classList.add("hidden");
  openModal(_slackModal);
}

function closeRemoveSlackModal() {
  closeModal(_slackModal);
}

async function handleRemoveSlack() {
  _slackModalError.classList.add("hidden");
  setModalBusy(_slackModalConfirm, _slackModalCancel, true, "Removing…");
  try {
    renderSlackStatus(await SettingsService.deleteSlackConfig());
    closeRemoveSlackModal();
    Toast.show("Slack webhook removed");
  } catch (_e) {
    _slackModalError.textContent = "Failed to remove Slack webhook.";
    _slackModalError.classList.remove("hidden");
  } finally {
    setModalBusy(_slackModalConfirm, _slackModalCancel, false);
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
