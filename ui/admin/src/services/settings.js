import { adminClient } from "./http.js";

export async function getNotificationEmails() {
  return adminClient.request("GET", "/v1/admin/settings/notification-emails");
}

export async function putNotificationEmails(emails) {
  return adminClient.request("PUT", "/v1/admin/settings/notification-emails", { emails });
}
