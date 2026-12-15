import { adminClient } from "./http.js";

export async function getNotificationEmails() {
  return adminClient.request("GET", "/v1/admin/settings/notification-emails");
}

export async function putNotificationEmails(emails) {
  return adminClient.request("PUT", "/v1/admin/settings/notification-emails", { emails });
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

export async function testNotificationEmails() {
  return adminClient.request("POST", "/v1/admin/settings/notification-emails/test");
}

export async function getUsageReportEmails() {
  return adminClient.request("GET", "/v1/admin/settings/usage-report-emails");
}

export async function putUsageReportEmails(emails) {
  return adminClient.request("PUT", "/v1/admin/settings/usage-report-emails", { emails });
}

export async function testUsageReportEmails() {
  return adminClient.request("POST", "/v1/admin/settings/usage-report-emails/test");
}
