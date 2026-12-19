import { adminClient } from "./http.js";

export async function get({ month, year, granularity = "monthly", tenantId } = {}) {
  const params = new URLSearchParams();
  if (granularity === "ytd") {
    if (year) {
      params.set("year", year);
    }
  } else {
    if (month) {
      params.set("month", month);
    }
  }
  if (tenantId) {
    params.set("tenant_id", tenantId);
  }
  params.set("granularity", granularity);
  const qs = params.toString() ? `?${params}` : "";
  return adminClient.request("GET", `/v1/admin/usage${qs}`);
}
