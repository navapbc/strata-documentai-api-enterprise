import { HIDE_SENSITIVE_DATA_KEY } from "./session.js";

export const MASKED_VALUE = "••••••••";

export function isHideSensitiveData() {
  return sessionStorage.getItem(HIDE_SENSITIVE_DATA_KEY) === "true";
}
