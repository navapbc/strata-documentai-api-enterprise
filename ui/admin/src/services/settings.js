import { adminClient } from "./http.js";

export async function listRecipients() {
  return adminClient.request("GET", "/v1/admin/settings/notification-recipients");
}

export async function createRecipient(data) {
  return adminClient.request("POST", "/v1/admin/settings/notification-recipients", data);
}

export async function updateRecipient(id, data) {
  return adminClient.request("PUT", `/v1/admin/settings/notification-recipients/${id}`, data);
}

export async function deleteRecipient(id) {
  return adminClient.request("DELETE", `/v1/admin/settings/notification-recipients/${id}`);
}

export async function testRecipient(id) {
  return adminClient.request("POST", `/v1/admin/settings/notification-recipients/${id}/test`);
}

export async function getSlackConfig() {
  return adminClient.request("GET", "/v1/admin/settings/slack-config");
}

export async function putSlackConfig(config) {
  return adminClient.request("PUT", "/v1/admin/settings/slack-config", config);
}

export async function deleteSlackConfig() {
  return adminClient.request("DELETE", "/v1/admin/settings/slack-config");
}

export async function testSlackConfig() {
  return adminClient.request("POST", "/v1/admin/settings/slack-config/test");
}

export async function getDigestSchedule() {
  return adminClient.request("GET", "/v1/admin/settings/usage-digest-schedule");
}

export async function putDigestSchedule(schedule) {
  return adminClient.request("PUT", "/v1/admin/settings/usage-digest-schedule", schedule);
}
