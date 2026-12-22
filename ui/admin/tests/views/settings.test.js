import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { flush } from "../helpers.js";

const RECIPIENT_A = {
  id: "aaaa-1111",
  email: "a@example.com",
  sendAccessRequestNotifications: false,
  sendUsageReportNotifications: false,
  digestFrequency: "daily",
  digestDay: null,
};
const RECIPIENT_B = {
  id: "bbbb-2222",
  email: "b@example.com",
  sendAccessRequestNotifications: true,
  sendUsageReportNotifications: true,
  digestFrequency: "weekly",
  digestDay: 4, // Friday
};

let SettingsView;
let mockList, mockCreate, mockUpdate, mockDelete, mockTest, mockToast;
let mockGetSlack, mockPutSlack, mockDeleteSlack, mockTestSlack;
let mockGetSchedule, mockPutSchedule;

describe("settings view", () => {
  let root;

  beforeEach(async () => {
    vi.resetModules();

    mockList = vi.fn().mockResolvedValue([]);
    mockCreate = vi.fn();
    mockUpdate = vi.fn();
    mockDelete = vi.fn().mockResolvedValue(undefined);
    mockTest = vi.fn().mockResolvedValue({ status: "sent", recipient: "a@example.com" });
    mockToast = { show: vi.fn() };
    mockGetSlack = vi.fn().mockResolvedValue({ configured: false, webhook_hint: null });
    mockPutSlack = vi.fn();
    mockDeleteSlack = vi.fn().mockResolvedValue({ configured: false, webhook_hint: null });
    mockTestSlack = vi.fn().mockResolvedValue({ status: "sent" });
    mockGetSchedule = vi.fn().mockResolvedValue({ hour: 8, timezone: "America/New_York" });
    mockPutSchedule = vi.fn();

    vi.doMock("../../src/services/settings.js", () => ({
      listRecipients: mockList,
      createRecipient: mockCreate,
      updateRecipient: mockUpdate,
      deleteRecipient: mockDelete,
      testRecipient: mockTest,
      getSlackConfig: mockGetSlack,
      putSlackConfig: mockPutSlack,
      deleteSlackConfig: mockDeleteSlack,
      testSlackConfig: mockTestSlack,
      getDigestSchedule: mockGetSchedule,
      putDigestSchedule: mockPutSchedule,
    }));
    vi.doMock("../../src/components/toast.js", () => mockToast);

    SettingsView = await import("../../src/views/settings/settings.js");
    root = document.createElement("div");
    document.body.appendChild(root);
  });

  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("mounts and calls listRecipients", async () => {
    SettingsView.mount(root);
    await flush();
    expect(mockList).toHaveBeenCalled();
  });

  it("renders no rows when there are no recipients", async () => {
    SettingsView.mount(root);
    await flush();
    expect(root.querySelectorAll("#recipients-tbody tr").length).toBe(0);
  });

  it("renders each recipient as a table row", async () => {
    mockList.mockResolvedValue([RECIPIENT_A, RECIPIENT_B]);
    SettingsView.mount(root);
    await flush();
    const rows = root.querySelectorAll("#recipients-tbody tr");
    expect(rows.length).toBe(2);
    expect(rows[0].textContent).toContain("a@example.com");
    expect(rows[1].textContent).toContain("b@example.com");
  });

  it("sorts recipients alphabetically by email, including newly added ones", async () => {
    mockList.mockResolvedValue([
      { ...RECIPIENT_B, id: "z", email: "zed@example.com" },
      { ...RECIPIENT_A, id: "m", email: "mike@example.com" },
    ]);
    mockCreate.mockResolvedValue({ ...RECIPIENT_A, id: "a", email: "amy@example.com" });
    SettingsView.mount(root);
    await flush();

    const emails = () =>
      [...root.querySelectorAll("#recipients-tbody tr td:first-child")].map((td) => td.textContent);
    expect(emails()).toEqual(["mike@example.com", "zed@example.com"]);

    root.querySelector("#add-recipient-input").value = "amy@example.com";
    root
      .querySelector("#add-recipient-form")
      .dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();

    expect(emails()).toEqual(["amy@example.com", "mike@example.com", "zed@example.com"]);
  });

  it("checkboxes reflect stored notification preferences", async () => {
    mockList.mockResolvedValue([RECIPIENT_B]);
    SettingsView.mount(root);
    await flush();
    const [accessCb, digestCb] = root.querySelectorAll("#recipients-tbody input[type=checkbox]");
    expect(accessCb.checked).toBe(true);
    expect(digestCb.checked).toBe(true);
  });

  it("toggles are off for false preferences and mixed values render independently", async () => {
    mockList.mockResolvedValue([
      RECIPIENT_A,
      { ...RECIPIENT_B, sendAccessRequestNotifications: false, sendUsageReportNotifications: true },
    ]);
    SettingsView.mount(root);
    await flush();
    const boxes = [...root.querySelectorAll("#recipients-tbody input[type=checkbox]")];
    expect(boxes.map((b) => b.checked)).toEqual([false, false, false, true]);
  });

  it("toggling a checkbox calls updateRecipient", async () => {
    mockList.mockResolvedValue([RECIPIENT_A]);
    mockUpdate.mockResolvedValue({ ...RECIPIENT_A, sendAccessRequestNotifications: true });
    SettingsView.mount(root);
    await flush();

    const accessCb = root.querySelector(`#access-${RECIPIENT_A.id}`);
    accessCb.checked = true;
    accessCb.dispatchEvent(new Event("change"));
    await flush();

    expect(mockUpdate).toHaveBeenCalledWith(RECIPIENT_A.id, {
      email: RECIPIENT_A.email,
      sendAccessRequestNotifications: true,
      sendUsageReportNotifications: false,
      digestFrequency: "daily",
      digestDay: null,
    });
  });

  it("shows the spinner while saving, then restores the switch and flashes the row", async () => {
    mockList.mockResolvedValue([RECIPIENT_A]);
    let resolveUpdate;
    mockUpdate.mockReturnValue(
      new Promise((r) => {
        resolveUpdate = r;
      }),
    );
    SettingsView.mount(root);
    await flush();

    const accessCb = root.querySelector(`#access-${RECIPIENT_A.id}`);
    const row = accessCb.closest("tr");
    accessCb.checked = true;
    accessCb.dispatchEvent(new Event("change"));

    expect(row.querySelector(".toggle-spinner")).not.toBeNull();
    expect(root.querySelector(`#access-${RECIPIENT_A.id}`)).toBeNull();
    // the other toggle in the row stays usable
    expect(root.querySelector(`#digest-${RECIPIENT_A.id}`)).not.toBeNull();

    resolveUpdate({ ...RECIPIENT_A, sendAccessRequestNotifications: true });
    await flush();
    // the spinner is held for a minimum time even when the save is instant
    expect(row.querySelector(".toggle-spinner")).not.toBeNull();
    await new Promise((r) => setTimeout(r, 600));

    expect(row.querySelector(".toggle-spinner")).toBeNull();
    expect(root.querySelector(`#access-${RECIPIENT_A.id}`).checked).toBe(true);
    expect(row.classList.contains("saved")).toBe(true);
  });

  it("toggling digest sends the current signup value", async () => {
    mockList.mockResolvedValue([RECIPIENT_B]);
    mockUpdate.mockResolvedValue({ ...RECIPIENT_B, sendUsageReportNotifications: false });
    SettingsView.mount(root);
    await flush();

    const digestCb = root.querySelector(`#digest-${RECIPIENT_B.id}`);
    digestCb.checked = false;
    digestCb.dispatchEvent(new Event("change"));
    await flush();

    expect(mockUpdate).toHaveBeenCalledWith(RECIPIENT_B.id, {
      email: RECIPIENT_B.email,
      sendAccessRequestNotifications: true,
      sendUsageReportNotifications: false,
      digestFrequency: "weekly",
      digestDay: 4,
    });
  });

  it("frequency select calls updateRecipient with the new frequency", async () => {
    mockList.mockResolvedValue([RECIPIENT_B]);
    mockUpdate.mockResolvedValue({ ...RECIPIENT_B, digestFrequency: "monthly", digestDay: null });
    SettingsView.mount(root);
    await flush();

    const sel = root.querySelector(
      `select[aria-label="Digest frequency for ${RECIPIENT_B.email}"]`,
    );
    expect(sel.value).toBe("weekly");
    sel.value = "monthly";
    sel.dispatchEvent(new Event("change"));
    await flush();

    expect(mockUpdate).toHaveBeenCalledWith(RECIPIENT_B.id, {
      email: RECIPIENT_B.email,
      sendAccessRequestNotifications: true,
      sendUsageReportNotifications: true,
      digestFrequency: "monthly",
      digestDay: null,
    });
    expect(mockToast.show).toHaveBeenCalledWith("Digest frequency saved");
  });

  it("frequency select reverts on failure and shows error toast", async () => {
    mockList.mockResolvedValue([RECIPIENT_B]);
    mockUpdate.mockRejectedValue(new Error("network"));
    SettingsView.mount(root);
    await flush();

    const sel = root.querySelector(
      `select[aria-label="Digest frequency for ${RECIPIENT_B.email}"]`,
    );
    sel.value = "monthly";
    sel.dispatchEvent(new Event("change"));
    await flush();

    expect(sel.value).toBe("weekly");
    expect(mockToast.show).toHaveBeenCalledWith("Failed to update recipient", "error");
  });

  it("frequency select defaults to daily for recipients without the field", async () => {
    const legacy = {
      id: "cccc-3333",
      email: "c@example.com",
      sendAccessRequestNotifications: false,
      sendUsageReportNotifications: false,
    };
    mockList.mockResolvedValue([legacy]);
    SettingsView.mount(root);
    await flush();

    const sel = root.querySelector(`select[aria-label="Digest frequency for ${legacy.email}"]`);
    expect(sel.value).toBe("daily");
  });

  it("is read-only when hide sensitive data is on", async () => {
    sessionStorage.setItem("hide_sensitive_data", "true");
    try {
      mockList.mockResolvedValue([RECIPIENT_B]);
      SettingsView.mount(root);
      await flush();

      expect(root.querySelector("#add-recipient-form").classList.contains("hidden")).toBe(true);
      expect(root.querySelector(`[aria-label="Remove ${RECIPIENT_B.email}"]`)).toBeNull();
      expect(
        root.querySelector(`[aria-label="Send test email to ${RECIPIENT_B.email}"]`),
      ).toBeNull();
      for (const el of root.querySelectorAll("#recipients-tbody input, #recipients-tbody select")) {
        expect(el.disabled).toBe(true);
      }
    } finally {
      sessionStorage.removeItem("hide_sensitive_data");
    }
  });

  it("frequency select is disabled until digest is on", async () => {
    mockList.mockResolvedValue([RECIPIENT_A, RECIPIENT_B]);
    SettingsView.mount(root);
    await flush();

    const sel = (r) => root.querySelector(`select[aria-label="Digest frequency for ${r.email}"]`);
    expect(sel(RECIPIENT_A).disabled).toBe(true);
    expect(sel(RECIPIENT_B).disabled).toBe(false);

    mockUpdate.mockResolvedValue({ ...RECIPIENT_A, sendUsageReportNotifications: true });
    const cb = root.querySelector(`#digest-${RECIPIENT_A.id}`);
    cb.checked = true;
    cb.dispatchEvent(new Event("change"));
    await flush();
    await new Promise((r) => setTimeout(r, 600));
    expect(sel(RECIPIENT_A).disabled).toBe(false);
  });

  it("day select is hidden for non-weekly recipients", async () => {
    mockList.mockResolvedValue([RECIPIENT_A]);
    SettingsView.mount(root);
    await flush();

    const daySel = root.querySelector(`select[aria-label="Digest day for ${RECIPIENT_A.email}"]`);
    expect(daySel.classList.contains("hidden")).toBe(true);
  });

  it("day select is visible and reflects digestDay for weekly recipients", async () => {
    mockList.mockResolvedValue([RECIPIENT_B]);
    SettingsView.mount(root);
    await flush();

    const daySel = root.querySelector(`select[aria-label="Digest day for ${RECIPIENT_B.email}"]`);
    expect(daySel.classList.contains("hidden")).toBe(false);
    expect(daySel.value).toBe("4"); // Friday
  });

  it("switching to weekly shows the day select", async () => {
    mockList.mockResolvedValue([RECIPIENT_A]);
    mockUpdate.mockResolvedValue({ ...RECIPIENT_A, digestFrequency: "weekly", digestDay: 0 });
    SettingsView.mount(root);
    await flush();

    const freqSel = root.querySelector(
      `select[aria-label="Digest frequency for ${RECIPIENT_A.email}"]`,
    );
    const daySel = root.querySelector(`select[aria-label="Digest day for ${RECIPIENT_A.email}"]`);
    freqSel.value = "weekly";
    freqSel.dispatchEvent(new Event("change"));

    expect(daySel.classList.contains("hidden")).toBe(false);
    await flush();
    expect(mockUpdate).toHaveBeenCalledWith(
      RECIPIENT_A.id,
      expect.objectContaining({
        digestFrequency: "weekly",
        digestDay: 0,
      }),
    );
  });

  it("switching away from weekly hides the day select", async () => {
    mockList.mockResolvedValue([RECIPIENT_B]);
    mockUpdate.mockResolvedValue({ ...RECIPIENT_B, digestFrequency: "daily", digestDay: null });
    SettingsView.mount(root);
    await flush();

    const freqSel = root.querySelector(
      `select[aria-label="Digest frequency for ${RECIPIENT_B.email}"]`,
    );
    const daySel = root.querySelector(`select[aria-label="Digest day for ${RECIPIENT_B.email}"]`);
    freqSel.value = "daily";
    freqSel.dispatchEvent(new Event("change"));

    expect(daySel.classList.contains("hidden")).toBe(true);
    await flush();
    expect(mockUpdate).toHaveBeenCalledWith(
      RECIPIENT_B.id,
      expect.objectContaining({
        digestFrequency: "daily",
        digestDay: null,
      }),
    );
  });

  it("changing the day select saves with the new day", async () => {
    mockList.mockResolvedValue([RECIPIENT_B]);
    mockUpdate.mockResolvedValue({ ...RECIPIENT_B, digestDay: 2 });
    SettingsView.mount(root);
    await flush();

    const daySel = root.querySelector(`select[aria-label="Digest day for ${RECIPIENT_B.email}"]`);
    daySel.value = "2";
    daySel.dispatchEvent(new Event("change"));
    await flush();

    expect(mockUpdate).toHaveBeenCalledWith(
      RECIPIENT_B.id,
      expect.objectContaining({
        digestFrequency: "weekly",
        digestDay: 2,
      }),
    );
  });

  it("failed checkbox update reverts the checkbox and shows error toast", async () => {
    mockList.mockResolvedValue([RECIPIENT_A]);
    mockUpdate.mockRejectedValue(new Error("network"));
    SettingsView.mount(root);
    await flush();

    const accessCb = root.querySelector(`#access-${RECIPIENT_A.id}`);
    accessCb.checked = true;
    accessCb.dispatchEvent(new Event("change"));
    await flush();

    expect(accessCb.checked).toBe(false);
    expect(mockToast.show).toHaveBeenCalledWith("Failed to update recipient", "error");
  });

  it("add form creates a recipient and appends a row", async () => {
    mockCreate.mockResolvedValue(RECIPIENT_A);
    SettingsView.mount(root);
    await flush();

    root.querySelector("#add-recipient-input").value = "a@example.com";
    root
      .querySelector("#add-recipient-form")
      .dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();

    expect(mockCreate).toHaveBeenCalledWith({ email: "a@example.com" });
    expect(root.querySelectorAll("#recipients-tbody tr").length).toBe(1);
    expect(root.querySelector("#add-recipient-input").value).toBe("");
    expect(mockToast.show).toHaveBeenCalledWith("a@example.com added");
  });

  it("add with empty input shows a message and does not call the API", async () => {
    SettingsView.mount(root);
    await flush();

    root.querySelector("#add-recipient-input").value = "   ";
    root
      .querySelector("#add-recipient-form")
      .dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();

    expect(mockCreate).not.toHaveBeenCalled();
    const err = root.querySelector("#add-recipient-error");
    expect(err.classList.contains("hidden")).toBe(false);
    expect(err.textContent).toContain("Enter an email address");
  });

  it("add with 409 shows inline duplicate error", async () => {
    mockCreate.mockRejectedValue({ status: 409 });
    SettingsView.mount(root);
    await flush();

    root.querySelector("#add-recipient-input").value = "a@example.com";
    root
      .querySelector("#add-recipient-form")
      .dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();

    expect(root.querySelector("#add-recipient-error").classList.contains("hidden")).toBe(false);
    expect(root.querySelector("#add-recipient-error").textContent).toContain("already in the list");
  });

  it("add with 422 shows inline invalid email error", async () => {
    mockCreate.mockRejectedValue({ status: 422 });
    SettingsView.mount(root);
    await flush();

    root.querySelector("#add-recipient-input").value = "bad";
    root
      .querySelector("#add-recipient-form")
      .dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();

    expect(root.querySelector("#add-recipient-error").textContent).toContain("Invalid email");
  });

  it("remove button opens the modal without deleting", async () => {
    mockList.mockResolvedValue([RECIPIENT_A]);
    SettingsView.mount(root);
    await flush();

    root.querySelector("#recipients-tbody tr .btn-icon-danger").click();
    await flush();

    const modal = root.querySelector("#remove-recipient-modal");
    expect(modal.classList.contains("hidden")).toBe(false);
    expect(root.querySelector("#remove-recipient-email").textContent).toBe(RECIPIENT_A.email);
    expect(mockDelete).not.toHaveBeenCalled();
  });

  it("cancelling the remove modal keeps the row", async () => {
    mockList.mockResolvedValue([RECIPIENT_A]);
    SettingsView.mount(root);
    await flush();

    root.querySelector("#recipients-tbody tr .btn-icon-danger").click();
    root.querySelector("#remove-recipient-cancel").click();
    await flush();

    expect(mockDelete).not.toHaveBeenCalled();
    expect(root.querySelector("#remove-recipient-modal").classList.contains("hidden")).toBe(true);
    expect(root.querySelectorAll("#recipients-tbody tr").length).toBe(1);
  });

  it("confirming the remove modal calls deleteRecipient and removes the row", async () => {
    mockList.mockResolvedValue([RECIPIENT_A, RECIPIENT_B]);
    SettingsView.mount(root);
    await flush();

    root.querySelector("#recipients-tbody tr .btn-icon-danger").click();
    root.querySelector("#remove-recipient-confirm").click();
    await flush();

    expect(mockDelete).toHaveBeenCalledWith(RECIPIENT_A.id);
    expect(root.querySelectorAll("#recipients-tbody tr").length).toBe(1);
    expect(root.querySelector("#remove-recipient-modal").classList.contains("hidden")).toBe(true);
    expect(mockToast.show).toHaveBeenCalledWith("a@example.com removed");
  });

  it("remove disables both modal buttons and shows progress while deleting", async () => {
    mockList.mockResolvedValue([RECIPIENT_A]);
    let resolveDelete;
    mockDelete.mockReturnValue(
      new Promise((r) => {
        resolveDelete = r;
      }),
    );
    SettingsView.mount(root);
    await flush();

    root.querySelector("#recipients-tbody tr .btn-icon-danger").click();
    const confirmBtn = root.querySelector("#remove-recipient-confirm");
    const cancelBtn = root.querySelector("#remove-recipient-cancel");
    confirmBtn.click();

    expect(confirmBtn.disabled).toBe(true);
    expect(cancelBtn.disabled).toBe(true);
    expect(confirmBtn.textContent).toBe("Removing…");

    resolveDelete();
    await flush();

    expect(confirmBtn.disabled).toBe(false);
    expect(cancelBtn.disabled).toBe(false);
    expect(confirmBtn.textContent).toBe("Remove");
  });

  it("failed remove shows the error in the modal and keeps the row", async () => {
    mockList.mockResolvedValue([RECIPIENT_A]);
    mockDelete.mockRejectedValue(new Error("network"));
    SettingsView.mount(root);
    await flush();

    root.querySelector("#recipients-tbody tr .btn-icon-danger").click();
    root.querySelector("#remove-recipient-confirm").click();
    await flush();

    expect(root.querySelectorAll("#recipients-tbody tr").length).toBe(1);
    const err = root.querySelector("#remove-recipient-error");
    expect(err.classList.contains("hidden")).toBe(false);
    expect(err.textContent).toContain("Failed to remove");
  });

  it("test button opens a confirm step without sending", async () => {
    mockList.mockResolvedValue([RECIPIENT_A]);
    SettingsView.mount(root);
    await flush();

    root.querySelector("#recipients-tbody tr .btn-icon:not(.btn-icon-danger)").click();
    await flush();

    expect(mockTest).not.toHaveBeenCalled();
    expect(root.querySelector("#test-recipient-modal").classList.contains("hidden")).toBe(false);
    expect(root.querySelector("#test-recipient-title").textContent).toBe("Send test email?");
    expect(root.querySelector("#test-recipient-message").textContent).toContain(RECIPIENT_A.email);
    expect(root.querySelector("#test-recipient-send").classList.contains("hidden")).toBe(false);
    expect(root.querySelector("#test-recipient-close").classList.contains("hidden")).toBe(true);
  });

  it("cancelling the test modal does not send", async () => {
    mockList.mockResolvedValue([RECIPIENT_A]);
    SettingsView.mount(root);
    await flush();

    root.querySelector("#recipients-tbody tr .btn-icon:not(.btn-icon-danger)").click();
    root.querySelector("#test-recipient-cancel").click();
    await flush();

    expect(mockTest).not.toHaveBeenCalled();
    expect(root.querySelector("#test-recipient-modal").classList.contains("hidden")).toBe(true);
  });

  it("confirming sends the test email and shows the sent result", async () => {
    mockList.mockResolvedValue([RECIPIENT_A]);
    SettingsView.mount(root);
    await flush();

    root.querySelector("#recipients-tbody tr .btn-icon:not(.btn-icon-danger)").click();
    root.querySelector("#test-recipient-send").click();
    await flush();

    expect(mockTest).toHaveBeenCalledWith(RECIPIENT_A.id);
    expect(root.querySelector("#test-recipient-title").textContent).toBe("Test email sent");
    expect(root.querySelector("#test-recipient-message").textContent).toContain(RECIPIENT_A.email);
    expect(root.querySelector("#test-recipient-send").classList.contains("hidden")).toBe(true);
    expect(root.querySelector("#test-recipient-close").classList.contains("hidden")).toBe(false);

    root.querySelector("#test-recipient-close").click();
    expect(root.querySelector("#test-recipient-modal").classList.contains("hidden")).toBe(true);
  });

  it("failed test shows the failed result", async () => {
    mockList.mockResolvedValue([RECIPIENT_A]);
    mockTest.mockRejectedValue(new Error("network"));
    SettingsView.mount(root);
    await flush();

    root.querySelector("#recipients-tbody tr .btn-icon:not(.btn-icon-danger)").click();
    root.querySelector("#test-recipient-send").click();
    await flush();

    expect(root.querySelector("#test-recipient-modal").classList.contains("hidden")).toBe(false);
    expect(root.querySelector("#test-recipient-title").textContent).toBe("Test email failed");
  });

  it("status badge shows Not configured when empty", async () => {
    SettingsView.mount(root);
    await flush();
    const badge = root.querySelector("#recipients-status");
    expect(badge.textContent).toBe("Not configured");
    expect(badge.classList.contains("badge-muted")).toBe(true);
  });

  it("status badge shows recipient count", async () => {
    mockList.mockResolvedValue([RECIPIENT_A]);
    SettingsView.mount(root);
    await flush();
    const badge = root.querySelector("#recipients-status");
    expect(badge.textContent).toBe("1 recipient");
    expect(badge.classList.contains("badge-success")).toBe(true);
  });

  it("status badge pluralizes", async () => {
    mockList.mockResolvedValue([RECIPIENT_A, RECIPIENT_B]);
    SettingsView.mount(root);
    await flush();
    expect(root.querySelector("#recipients-status").textContent).toBe("2 recipients");
  });

  it("shows Loading… badge before data arrives", async () => {
    mockList.mockReturnValue(new Promise(() => {}));
    mockGetSlack.mockReturnValue(new Promise(() => {}));
    SettingsView.mount(root);
    expect(root.querySelector("#recipients-status").textContent).toBe("Loading…");
    expect(root.querySelector("#slack-config-status").textContent).toBe("Loading…");
  });

  it("add form is locked until list loads", async () => {
    let resolve;
    mockList.mockReturnValue(new Promise((r) => (resolve = r)));
    SettingsView.mount(root);
    expect(root.querySelector("#add-recipient-input").disabled).toBe(true);
    expect(root.querySelector("#add-recipient-form button").disabled).toBe(true);

    resolve([RECIPIENT_A]);
    await flush();
    expect(root.querySelector("#add-recipient-input").disabled).toBe(false);
    expect(root.querySelector("#add-recipient-form button").disabled).toBe(false);
  });

  it("load failure shows Unavailable badge and error toast, keeps form locked", async () => {
    mockList.mockRejectedValue(new Error("network"));
    SettingsView.mount(root);
    await flush();
    const badge = root.querySelector("#recipients-status");
    expect(badge.textContent).toBe("Unavailable");
    expect(badge.classList.contains("badge-danger")).toBe(true);
    expect(root.querySelector("#add-recipient-input").disabled).toBe(true);
    expect(mockToast.show).toHaveBeenCalledWith("Failed to load notification recipients", "error");
  });

  it("shows Unavailable on the Slack badge when the config fails to load", async () => {
    mockGetSlack.mockRejectedValue(new Error("network"));
    SettingsView.mount(root);
    await flush();
    const badge = root.querySelector("#slack-config-status");
    expect(badge.textContent).toBe("Unavailable");
    expect(badge.classList.contains("badge-danger")).toBe(true);
    expect(root.querySelector("#test-slack-btn").disabled).toBe(true);
  });

  describe("slack card", () => {
    const status = (r) => r.querySelector("#slack-config-status");

    it("shows Not configured with Send test disabled and Remove hidden", async () => {
      SettingsView.mount(root);
      await flush();
      expect(status(root).textContent).toBe("Not configured");
      expect(root.querySelector("#test-slack-btn").disabled).toBe(true);
      expect(root.querySelector("#remove-slack-btn").classList.contains("hidden")).toBe(true);
      expect(root.querySelector("#slack-config-hint").classList.contains("hidden")).toBe(true);
    });

    it("shows Connected, masked hint, and enables actions when configured", async () => {
      mockGetSlack.mockResolvedValue({
        configured: true,
        webhook_hint: "https://hooks.slack.com/services/T01/B02/••••••••",
      });
      SettingsView.mount(root);
      await flush();
      expect(status(root).textContent).toBe("Connected");
      expect(status(root).classList.contains("badge-success")).toBe(true);
      expect(root.querySelector("#slack-config-hint").textContent).toContain("T01/B02");
      expect(root.querySelector("#test-slack-btn").disabled).toBe(false);
      expect(root.querySelector("#remove-slack-btn").classList.contains("hidden")).toBe(false);
    });

    it("rejects a non-Slack URL with an inline error and does not save", async () => {
      SettingsView.mount(root);
      await flush();
      root.querySelector("#slack-webhook-url").value = "https://example.com/hook";
      root
        .querySelector("#slack-config-form")
        .dispatchEvent(new Event("submit", { cancelable: true }));
      await flush();
      expect(mockPutSlack).not.toHaveBeenCalled();
      expect(root.querySelector("#slack-config-error").classList.contains("hidden")).toBe(false);
    });

    it("clears the inline error when the user types", async () => {
      SettingsView.mount(root);
      await flush();
      const input = root.querySelector("#slack-webhook-url");
      input.value = "nope";
      root
        .querySelector("#slack-config-form")
        .dispatchEvent(new Event("submit", { cancelable: true }));
      input.dispatchEvent(new Event("input"));
      expect(root.querySelector("#slack-config-error").classList.contains("hidden")).toBe(true);
    });

    it("saves a valid URL, clears the field, and updates the status", async () => {
      const url = "https://hooks.slack.com/services/T01/B02/secret";
      mockPutSlack.mockResolvedValue({
        configured: true,
        webhook_hint: "https://hooks.slack.com/services/T01/B02/••••••••",
      });
      SettingsView.mount(root);
      await flush();
      root.querySelector("#slack-webhook-url").value = url;
      root
        .querySelector("#slack-config-form")
        .dispatchEvent(new Event("submit", { cancelable: true }));
      await flush();
      expect(mockPutSlack).toHaveBeenCalledWith({ webhook_url: url });
      expect(root.querySelector("#slack-webhook-url").value).toBe("");
      expect(status(root).textContent).toBe("Connected");
      expect(mockToast.show).toHaveBeenCalledWith("Slack config saved");
    });

    it("Send test message calls the test endpoint", async () => {
      mockGetSlack.mockResolvedValue({ configured: true, webhook_hint: null });
      SettingsView.mount(root);
      await flush();
      root.querySelector("#test-slack-btn").click();
      await flush();
      expect(mockTestSlack).toHaveBeenCalled();
      expect(mockToast.show).toHaveBeenCalledWith("Test Slack message sent");
    });

    it("Remove opens the modal and confirming resets the card", async () => {
      mockGetSlack.mockResolvedValue({ configured: true, webhook_hint: null });
      SettingsView.mount(root);
      await flush();
      root.querySelector("#remove-slack-btn").click();
      expect(root.querySelector("#remove-slack-modal").classList.contains("hidden")).toBe(false);
      expect(mockDeleteSlack).not.toHaveBeenCalled();
      root.querySelector("#remove-slack-confirm").click();
      await flush();
      expect(mockDeleteSlack).toHaveBeenCalled();
      expect(status(root).textContent).toBe("Not configured");
      expect(root.querySelector("#test-slack-btn").disabled).toBe(true);
      expect(root.querySelector("#remove-slack-modal").classList.contains("hidden")).toBe(true);
    });

    it("Cancel closes the modal without removing", async () => {
      mockGetSlack.mockResolvedValue({ configured: true, webhook_hint: null });
      SettingsView.mount(root);
      await flush();
      root.querySelector("#remove-slack-btn").click();
      root.querySelector("#remove-slack-cancel").click();
      await flush();
      expect(mockDeleteSlack).not.toHaveBeenCalled();
      expect(status(root).textContent).toBe("Connected");
      expect(root.querySelector("#remove-slack-modal").classList.contains("hidden")).toBe(true);
    });

    it("failed Remove shows the error in the modal", async () => {
      mockGetSlack.mockResolvedValue({ configured: true, webhook_hint: null });
      mockDeleteSlack.mockRejectedValue(new Error("network"));
      SettingsView.mount(root);
      await flush();
      root.querySelector("#remove-slack-btn").click();
      root.querySelector("#remove-slack-confirm").click();
      await flush();
      const err = root.querySelector("#remove-slack-error");
      expect(err.classList.contains("hidden")).toBe(false);
      expect(status(root).textContent).toBe("Connected");
    });
  });

  it("unmount clears root", () => {
    SettingsView.mount(root);
    SettingsView.unmount(root);
    expect(root.children.length).toBe(0);
  });
  describe("digest send time card", () => {
    const hour = (r) => r.querySelector("#digest-schedule-hour");
    const tz = (r) => r.querySelector("#digest-schedule-timezone");
    const status = (r) => r.querySelector("#digest-schedule-status");
    const submit = (r) =>
      r
        .querySelector("#digest-schedule-form")
        .dispatchEvent(new Event("submit", { cancelable: true }));

    it("starts locked with a Loading… badge", () => {
      mockGetSchedule.mockReturnValue(new Promise(() => {}));
      SettingsView.mount(root);
      expect(status(root).textContent).toBe("Loading…");
      expect(hour(root).disabled).toBe(true);
      expect(root.querySelector("#digest-schedule-form button").disabled).toBe(true);
    });

    it("offers 24 hours and shows the saved schedule", async () => {
      SettingsView.mount(root);
      await flush();
      expect(hour(root).options.length).toBe(24);
      expect(hour(root).options[0].textContent).toBe("12 AM");
      expect(hour(root).options[13].textContent).toBe("1 PM");
      expect(hour(root).value).toBe("8");
      expect(tz(root).value).toBe("America/New_York");
      expect(status(root).textContent).toBe("8 AM Eastern");
      expect(hour(root).disabled).toBe(false);
    });

    it("adds a saved time zone that is not in the list", async () => {
      mockGetSchedule.mockResolvedValue({ hour: 9, timezone: "Europe/London" });
      SettingsView.mount(root);
      await flush();
      expect(tz(root).value).toBe("Europe/London");
      expect(status(root).textContent).toBe("9 AM Europe/London");
    });

    it("saves the selected hour and time zone", async () => {
      mockPutSchedule.mockResolvedValue({ hour: 14, timezone: "America/Chicago" });
      SettingsView.mount(root);
      await flush();

      hour(root).value = "14";
      tz(root).value = "America/Chicago";
      submit(root);
      await flush();

      expect(mockPutSchedule).toHaveBeenCalledWith({ hour: 14, timezone: "America/Chicago" });
      expect(status(root).textContent).toBe("2 PM Central");
      expect(mockToast.show).toHaveBeenCalledWith("Digest send time saved");
    });

    it("shows an error toast when saving fails", async () => {
      mockPutSchedule.mockRejectedValue(new Error("network"));
      SettingsView.mount(root);
      await flush();
      submit(root);
      await flush();
      expect(mockToast.show).toHaveBeenCalledWith("Failed to save digest send time", "error");
      expect(hour(root).disabled).toBe(false);
    });

    it("shows Unavailable and stays locked when loading fails", async () => {
      mockGetSchedule.mockRejectedValue(new Error("network"));
      SettingsView.mount(root);
      await flush();
      expect(status(root).textContent).toBe("Unavailable");
      expect(status(root).classList.contains("badge-danger")).toBe(true);
      expect(hour(root).disabled).toBe(true);
      expect(mockToast.show).toHaveBeenCalledWith("Failed to load digest send time", "error");
    });
  });
});
