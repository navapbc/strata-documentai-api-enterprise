import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { flush } from "../helpers.js";

let SettingsView, mockGet, mockPut, mockToast;

describe("settings view", () => {
  let root;

  beforeEach(async () => {
    vi.resetModules();

    mockGet = vi.fn().mockResolvedValue({ emails: [] });
    mockPut = vi.fn().mockResolvedValue({ emails: [] });
    mockToast = { show: vi.fn() };

    vi.doMock("../../src/services/settings.js", () => ({
      getNotificationEmails: mockGet,
      putNotificationEmails: mockPut,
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

  it("shows empty state when list is empty", async () => {
    SettingsView.mount(root);
    await flush();
    expect(root.querySelector("#notification-emails-empty").classList.contains("hidden")).toBe(
      false,
    );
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
    expect(root.querySelector("#notification-emails-empty").classList.contains("hidden")).toBe(
      true,
    );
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

  it("unmount clears root", () => {
    SettingsView.mount(root);
    SettingsView.unmount(root);
    expect(root.children.length).toBe(0);
  });
});
