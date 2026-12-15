import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { flush } from "../helpers.js";

let SettingsView, mockGet, mockPut, mockToast;
let mockGetSlack, mockPutSlack, mockDeleteSlack, mockTestSlack;

describe("settings view", () => {
  let root;

  beforeEach(async () => {
    vi.resetModules();

    mockGet = vi.fn().mockResolvedValue({ emails: [] });
    mockPut = vi.fn().mockResolvedValue({ emails: [] });
    mockToast = { show: vi.fn() };
    mockGetSlack = vi.fn().mockResolvedValue({ configured: false, webhook_hint: null });
    mockPutSlack = vi.fn();
    mockDeleteSlack = vi.fn().mockResolvedValue({ configured: false, webhook_hint: null });
    mockTestSlack = vi.fn().mockResolvedValue({ status: "sent" });

    vi.doMock("../../src/services/settings.js", () => ({
      getNotificationEmails: mockGet,
      putNotificationEmails: mockPut,
      testNotificationEmails: vi.fn(),
      getSlackConfig: mockGetSlack,
      putSlackConfig: mockPutSlack,
      deleteSlackConfig: mockDeleteSlack,
      testSlackConfig: mockTestSlack,
      getUsageReportEmails: vi.fn().mockResolvedValue({ emails: [] }),
      putUsageReportEmails: vi.fn().mockResolvedValue({ emails: [] }),
      testUsageReportEmails: vi.fn().mockResolvedValue({ status: "sent" }),
    }));
    vi.doMock("../../src/components/toast.js", () => mockToast);

    SettingsView = await import("../../src/views/settings/settings.js");
    root = document.createElement("div");
    document.body.appendChild(root);
  });

  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("mounts and calls getNotificationEmails", async () => {
    SettingsView.mount(root);
    await flush();
    expect(mockGet).toHaveBeenCalled();
  });

  it("renders no list items when there are no addresses", async () => {
    SettingsView.mount(root);
    await flush();
    expect(root.querySelectorAll("#notification-emails-list li").length).toBe(0);
  });

  it("renders each email as a list item", async () => {
    mockGet.mockResolvedValue({ emails: ["a@example.com", "b@example.com"] });
    SettingsView.mount(root);
    await flush();
    const items = root.querySelectorAll("#notification-emails-list li");
    expect(items.length).toBe(2);
    expect(items[0].textContent).toContain("a@example.com");
    expect(items[1].textContent).toContain("b@example.com");
  });

  it("add form appends address and saves", async () => {
    mockGet.mockResolvedValue({ emails: ["a@example.com"] });
    mockPut.mockResolvedValue({ emails: ["a@example.com", "b@example.com"] });
    SettingsView.mount(root);
    await flush();

    root.querySelector("#add-email-input").value = "b@example.com";
    root.querySelector("#add-email-form").dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();

    expect(mockPut).toHaveBeenCalledWith(["a@example.com", "b@example.com"]);
    expect(mockToast.show).toHaveBeenCalledWith("Notification emails saved");
    expect(root.querySelector("#add-email-input").value).toBe("");
  });

  it("add with duplicate shows inline error and does not save", async () => {
    mockGet.mockResolvedValue({ emails: ["a@example.com"] });
    SettingsView.mount(root);
    await flush();

    root.querySelector("#add-email-input").value = "a@example.com";
    root.querySelector("#add-email-form").dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();

    expect(mockPut).not.toHaveBeenCalled();
    expect(root.querySelector("#add-email-error").classList.contains("hidden")).toBe(false);
  });

  it("add with empty input does nothing", async () => {
    SettingsView.mount(root);
    await flush();

    root.querySelector("#add-email-input").value = "   ";
    root.querySelector("#add-email-form").dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();

    expect(mockPut).not.toHaveBeenCalled();
  });

  it("remove button saves list without that address", async () => {
    mockGet.mockResolvedValue({ emails: ["a@example.com", "b@example.com"] });
    mockPut.mockResolvedValue({ emails: ["b@example.com"] });
    SettingsView.mount(root);
    await flush();

    root.querySelector("#notification-emails-list li .btn-icon-danger").click();
    await flush();

    expect(mockPut).toHaveBeenCalledWith(["b@example.com"]);
    expect(mockToast.show).toHaveBeenCalledWith("Notification emails saved");
  });

  it("load failure shows error toast", async () => {
    mockGet.mockRejectedValue(new Error("network"));
    SettingsView.mount(root);
    await flush();
    expect(mockToast.show).toHaveBeenCalledWith("Failed to load notification emails", "error");
  });

  it("save failure shows error toast", async () => {
    mockGet.mockResolvedValue({ emails: [] });
    mockPut.mockRejectedValue(new Error("network"));
    SettingsView.mount(root);
    await flush();

    root.querySelector("#add-email-input").value = "a@example.com";
    root.querySelector("#add-email-form").dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();

    expect(mockToast.show).toHaveBeenCalledWith("Failed to save notification emails", "error");
  });

  it("email badge shows Not configured when there are no addresses", async () => {
    SettingsView.mount(root);
    await flush();
    const badge = root.querySelector("#email-config-status");
    expect(badge.textContent).toBe("Not configured");
    expect(badge.classList.contains("badge-muted")).toBe(true);
  });

  it("email badge shows the recipient count", async () => {
    mockGet.mockResolvedValue({ emails: ["a@example.com"] });
    SettingsView.mount(root);
    await flush();
    const badge = root.querySelector("#email-config-status");
    expect(badge.textContent).toBe("1 recipient");
    expect(badge.classList.contains("badge-success")).toBe(true);
  });

  it("email badge pluralizes and updates after adding an address", async () => {
    mockGet.mockResolvedValue({ emails: ["a@example.com"] });
    mockPut.mockResolvedValue({ emails: ["a@example.com", "b@example.com"] });
    SettingsView.mount(root);
    await flush();
    root.querySelector("#add-email-input").value = "b@example.com";
    root.querySelector("#add-email-form").dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(root.querySelector("#email-config-status").textContent).toBe("2 recipients");
  });

  it("shows loading badges and a loading row before the data arrives", async () => {
    mockGet.mockReturnValue(new Promise(() => {}));
    mockGetSlack.mockReturnValue(new Promise(() => {}));
    SettingsView.mount(root);
    expect(root.querySelector("#email-config-status").textContent).toBe("Loading…");
    expect(root.querySelector("#slack-config-status").textContent).toBe("Loading…");
    expect(root.querySelector("#notification-emails-list").textContent).toContain("Loading");
    expect(root.querySelector("#notification-emails-list").getAttribute("aria-busy")).toBe("true");
  });

  it("locks the add form until the list has loaded", async () => {
    let resolve;
    mockGet.mockReturnValue(new Promise((r) => (resolve = r)));
    SettingsView.mount(root);
    expect(root.querySelector("#add-email-input").disabled).toBe(true);
    expect(root.querySelector("#add-email-form button").disabled).toBe(true);

    resolve({ emails: ["a@example.com"] });
    await flush();
    expect(root.querySelector("#add-email-input").disabled).toBe(false);
    expect(root.querySelector("#add-email-form button").disabled).toBe(false);
    expect(root.querySelector("#notification-emails-list").getAttribute("aria-busy")).toBe("false");
    expect(root.querySelector(".email-list-loading")).toBeNull();
  });

  it("shows Unavailable and keeps the add form locked when the list fails to load", async () => {
    mockGet.mockRejectedValue(new Error("network"));
    SettingsView.mount(root);
    await flush();
    const badge = root.querySelector("#email-config-status");
    expect(badge.textContent).toBe("Unavailable");
    expect(badge.classList.contains("badge-danger")).toBe(true);
    expect(root.querySelector("#add-email-input").disabled).toBe(true);
    expect(root.querySelector(".email-list-loading")).toBeNull();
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

  it("disables Send test email until an address exists", async () => {
    SettingsView.mount(root);
    await flush();
    expect(root.querySelector("#test-email-btn").disabled).toBe(true);
  });

  it("enables Send test email when addresses exist", async () => {
    mockGet.mockResolvedValue({ emails: ["a@example.com"] });
    SettingsView.mount(root);
    await flush();
    expect(root.querySelector("#test-email-btn").disabled).toBe(false);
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

    it("Remove asks for confirmation and resets the card", async () => {
      mockGetSlack.mockResolvedValue({ configured: true, webhook_hint: null });
      const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
      SettingsView.mount(root);
      await flush();
      root.querySelector("#remove-slack-btn").click();
      await flush();
      expect(confirm).toHaveBeenCalled();
      expect(mockDeleteSlack).toHaveBeenCalled();
      expect(status(root).textContent).toBe("Not configured");
      expect(root.querySelector("#test-slack-btn").disabled).toBe(true);
      confirm.mockRestore();
    });

    it("Remove does nothing when the confirmation is declined", async () => {
      mockGetSlack.mockResolvedValue({ configured: true, webhook_hint: null });
      const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
      SettingsView.mount(root);
      await flush();
      root.querySelector("#remove-slack-btn").click();
      await flush();
      expect(mockDeleteSlack).not.toHaveBeenCalled();
      expect(status(root).textContent).toBe("Connected");
      confirm.mockRestore();
    });
  });

  describe("digest card", () => {
    let mockGetDigest, mockPutDigest, mockTestDigest;

    beforeEach(async () => {
      vi.resetModules();

      mockGetDigest = vi.fn().mockResolvedValue({ emails: [] });
      mockPutDigest = vi.fn().mockResolvedValue({ emails: [] });
      mockTestDigest = vi.fn().mockResolvedValue({ status: "sent" });

      vi.doMock("../../src/services/settings.js", () => ({
        getNotificationEmails: vi.fn().mockResolvedValue({ emails: [] }),
        putNotificationEmails: vi.fn().mockResolvedValue({ emails: [] }),
        testNotificationEmails: vi.fn(),
        getSlackConfig: vi.fn().mockResolvedValue({ configured: false, webhook_hint: null }),
        putSlackConfig: vi.fn(),
        deleteSlackConfig: vi.fn().mockResolvedValue({ configured: false, webhook_hint: null }),
        testSlackConfig: vi.fn(),
        getUsageReportEmails: mockGetDigest,
        putUsageReportEmails: mockPutDigest,
        testUsageReportEmails: mockTestDigest,
      }));
      vi.doMock("../../src/components/toast.js", () => mockToast);

      SettingsView = await import("../../src/views/settings/settings.js");
    });

    it("mounts and calls getUsageReportEmails", async () => {
      SettingsView.mount(root);
      await flush();
      expect(mockGetDigest).toHaveBeenCalled();
    });

    it("renders each digest email as a list item", async () => {
      mockGetDigest.mockResolvedValue({ emails: ["a@example.com", "b@example.com"] });
      SettingsView.mount(root);
      await flush();
      const items = root.querySelectorAll("#digest-emails-list li");
      expect(items.length).toBe(2);
      expect(items[0].textContent).toContain("a@example.com");
    });

    it("add form appends address and saves", async () => {
      mockGetDigest.mockResolvedValue({ emails: ["a@example.com"] });
      mockPutDigest.mockResolvedValue({ emails: ["a@example.com", "b@example.com"] });
      SettingsView.mount(root);
      await flush();

      root.querySelector("#add-digest-email-input").value = "b@example.com";
      root
        .querySelector("#add-digest-email-form")
        .dispatchEvent(new Event("submit", { cancelable: true }));
      await flush();

      expect(mockPutDigest).toHaveBeenCalledWith(["a@example.com", "b@example.com"]);
      expect(mockToast.show).toHaveBeenCalledWith("Digest emails saved");
      expect(root.querySelector("#add-digest-email-input").value).toBe("");
    });

    it("add with duplicate shows inline error and does not save", async () => {
      mockGetDigest.mockResolvedValue({ emails: ["a@example.com"] });
      SettingsView.mount(root);
      await flush();

      root.querySelector("#add-digest-email-input").value = "a@example.com";
      root
        .querySelector("#add-digest-email-form")
        .dispatchEvent(new Event("submit", { cancelable: true }));
      await flush();

      expect(mockPutDigest).not.toHaveBeenCalled();
      expect(root.querySelector("#add-digest-email-error").classList.contains("hidden")).toBe(
        false,
      );
    });

    it("remove button saves list without that address", async () => {
      mockGetDigest.mockResolvedValue({ emails: ["a@example.com", "b@example.com"] });
      mockPutDigest.mockResolvedValue({ emails: ["b@example.com"] });
      SettingsView.mount(root);
      await flush();

      root.querySelector("#digest-emails-list li .btn-icon-danger").click();
      await flush();

      expect(mockPutDigest).toHaveBeenCalledWith(["b@example.com"]);
    });

    it("load failure shows Unavailable badge and error toast", async () => {
      mockGetDigest.mockRejectedValue(new Error("network"));
      SettingsView.mount(root);
      await flush();
      const badge = root.querySelector("#digest-config-status");
      expect(badge.textContent).toBe("Unavailable");
      expect(badge.classList.contains("badge-danger")).toBe(true);
      expect(mockToast.show).toHaveBeenCalledWith("Failed to load digest emails", "error");
    });

    it("badge shows Not configured when empty", async () => {
      SettingsView.mount(root);
      await flush();
      const badge = root.querySelector("#digest-config-status");
      expect(badge.textContent).toBe("Not configured");
      expect(badge.classList.contains("badge-muted")).toBe(true);
    });

    it("badge shows recipient count when addresses exist", async () => {
      mockGetDigest.mockResolvedValue({ emails: ["a@example.com"] });
      SettingsView.mount(root);
      await flush();
      const badge = root.querySelector("#digest-config-status");
      expect(badge.textContent).toBe("1 recipient");
      expect(badge.classList.contains("badge-success")).toBe(true);
    });

    it("Send test email button is disabled until an address exists", async () => {
      SettingsView.mount(root);
      await flush();
      expect(root.querySelector("#test-digest-btn").disabled).toBe(true);
    });

    it("Send test email calls testUsageReportEmails and shows toast", async () => {
      mockGetDigest.mockResolvedValue({ emails: ["a@example.com"] });
      SettingsView.mount(root);
      await flush();
      root.querySelector("#test-digest-btn").click();
      await flush();
      expect(mockTestDigest).toHaveBeenCalled();
      expect(mockToast.show).toHaveBeenCalledWith("Test email sent");
    });
  });

  it("unmount clears root", () => {
    SettingsView.mount(root);
    SettingsView.unmount(root);
    expect(root.children.length).toBe(0);
  });
});
