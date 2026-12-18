import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { buildApiKey, buildTenant } from "../factories.js";

let KeysView, mockKeysList, mockKeysCreate, mockKeysRevoke, mockGetTenantId;

const { tenantId: TENANT_ID } = buildTenant();

function flush() {
  return new Promise((r) => setTimeout(r, 0));
}

describe("keys view", () => {
  let root;

  beforeEach(async () => {
    vi.resetModules();

    mockKeysList = vi.fn().mockResolvedValue({ keys: [] });
    mockKeysCreate = vi.fn().mockResolvedValue({ apiKey: "new-key-abc123" });
    mockKeysRevoke = vi.fn().mockResolvedValue({});
    mockGetTenantId = vi.fn().mockReturnValue(TENANT_ID);

    vi.doMock("../../src/services/keys.js", () => ({
      list: mockKeysList,
      create: mockKeysCreate,
      revoke: mockKeysRevoke,
    }));
    vi.doMock("../../src/state/tenant-context.js", () => ({
      getTenantId: mockGetTenantId,
      onChange: vi.fn(() => () => {}),
      refresh: vi.fn().mockResolvedValue(undefined),
      getOptions: vi.fn(() => []),
      mountSelect: vi.fn(),
      unmountSelect: vi.fn(),
    }));
    vi.doMock("../../src/utils/helpers.js", () => ({
      esc: (s) => s,
      formatDate: (d) => d || "-",
      showLoading: vi.fn(),
      setViewActions: vi.fn(),
      clearViewActions: vi.fn(),
      bindSortHeaders: vi.fn(() => () => {}),
      sortRows: (rows) => rows,
    }));

    // Mock global tenant select for openCreateModal
    const globalSelect = document.createElement("select");
    globalSelect.id = "global-tenant-select";
    const opt = document.createElement("option");
    opt.value = TENANT_ID;
    opt.textContent = "Acme Corp";
    globalSelect.appendChild(opt);
    document.body.appendChild(globalSelect);

    KeysView = await import("../../src/views/keys/keys.js");
    root = document.createElement("div");
    document.body.appendChild(root);
  });

  afterEach(() => {
    document.body.innerHTML = "";
  });

  // --- Render ---

  it("mounts and calls list on load", async () => {
    KeysView.mount(root);
    await flush();
    expect(mockKeysList).toHaveBeenCalledWith({ includeInactive: false, tenantId: TENANT_ID });
  });

  it("renders keys in table", async () => {
    mockKeysList.mockResolvedValue({ keys: [buildApiKey()] });
    KeysView.mount(root);
    await flush();
    expect(root.querySelectorAll("#keys-tbody tr").length).toBe(1);
    expect(root.querySelector("#no-keys").classList.contains("hidden")).toBe(true);
  });

  it("shows no-keys message when empty", async () => {
    mockKeysList.mockResolvedValue({ keys: [] });
    KeysView.mount(root);
    await flush();
    expect(root.querySelector("#no-keys").classList.contains("hidden")).toBe(false);
  });

  it("revoked keys show badge-revoked status and no action button", async () => {
    mockKeysList.mockResolvedValue({ keys: [buildApiKey({ isActive: false })] });
    KeysView.mount(root);
    await flush();
    const tbody = root.querySelector("#keys-tbody");
    expect(tbody.querySelector(".badge-revoked")).toBeTruthy();
    expect(tbody.querySelector(".btn-icon-danger")).toBeFalsy();
  });

  it("active keys show badge-active status", async () => {
    mockKeysList.mockResolvedValue({ keys: [buildApiKey({ isActive: true })] });
    KeysView.mount(root);
    await flush();
    expect(root.querySelector("#keys-tbody .badge-active")).toBeTruthy();
  });

  it("active keys sort before revoked keys", async () => {
    mockKeysList.mockResolvedValue({
      keys: [
        buildApiKey({ isActive: false, apiKeyName: "revoked-key" }),
        buildApiKey({ isActive: true, apiKeyName: "active-key" }),
      ],
    });
    KeysView.mount(root);
    await flush();
    const rows = root.querySelectorAll("#keys-tbody tr");
    expect(rows[0].querySelector(".badge-active")).toBeTruthy();
    expect(rows[1].querySelector(".badge-revoked")).toBeTruthy();
  });

  // --- Revoke interaction ---

  it("clicking revoke button opens revoke modal", async () => {
    const key = buildApiKey();
    mockKeysList.mockResolvedValue({ keys: [key] });
    KeysView.mount(root);
    await flush();

    root.querySelector(".btn-icon-danger").click();

    const modal = root.querySelector("#revoke-modal");
    expect(modal.classList.contains("hidden")).toBe(false);
    expect(root.querySelector("#revoke-key-prefix").textContent).toBe(key.keyPrefix);
  });

  it("confirm revoke calls service and reloads", async () => {
    const key = buildApiKey();
    mockKeysList.mockResolvedValue({ keys: [key] });
    KeysView.mount(root);
    await flush();

    root.querySelector(".btn-icon-danger").click();
    root.querySelector("#confirm-revoke").click();
    await flush();

    expect(mockKeysRevoke).toHaveBeenCalledWith(key.keyPrefix);
    expect(mockKeysList).toHaveBeenCalledTimes(2);
  });

  it("cancel revoke closes modal without calling service", async () => {
    mockKeysList.mockResolvedValue({ keys: [buildApiKey()] });
    KeysView.mount(root);
    await flush();

    root.querySelector(".btn-icon-danger").click();
    root.querySelector("#cancel-revoke").click();

    expect(root.querySelector("#revoke-modal").classList.contains("hidden")).toBe(true);
    expect(mockKeysRevoke).not.toHaveBeenCalled();
  });

  // --- Create interaction ---

  it("create form submits and shows new key", async () => {
    KeysView.mount(root);
    await flush();

    const tenantSelect = root.querySelector("#key-tenant");
    const opt = document.createElement("option");
    opt.value = TENANT_ID;
    opt.textContent = "Test Tenant";
    tenantSelect.appendChild(opt);
    tenantSelect.value = TENANT_ID;

    root.querySelector("#api-key-name").value = "my-new-key";
    root.querySelector("#client-environment").value = "prod";
    root.querySelector("#client-email").value = "dev@co.com";
    root.querySelector("#create-form").dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();

    expect(mockKeysCreate).toHaveBeenCalledWith(
      "my-new-key",
      "prod",
      undefined,
      "dev@co.com",
      TENANT_ID,
    );
    expect(root.querySelector("#new-key-value").textContent).toBe("new-key-abc123");
    expect(root.querySelector("#key-created-modal").classList.contains("hidden")).toBe(false);
  });

  it("close-created button hides key modal", async () => {
    KeysView.mount(root);
    root.querySelector("#key-created-modal").classList.remove("hidden");
    root.querySelector("#close-created").click();
    expect(root.querySelector("#key-created-modal").classList.contains("hidden")).toBe(true);
  });

  it("opening create modal calls TenantContext.refresh", async () => {
    const { refresh } = await import("../../src/state/tenant-context.js");
    KeysView.mount(root);
    await flush();

    const Helpers = await import("../../src/utils/helpers.js");
    const createBtn = Helpers.setViewActions.mock.calls
      .flat()
      .find((el) => el?.textContent === "Create Key");
    createBtn.click();
    await flush();

    expect(refresh).toHaveBeenCalledOnce();
  });

  // --- Cleanup ---

  it("unmount cleans up", () => {
    KeysView.mount(root);
    KeysView.unmount(root);
    expect(root.children.length).toBe(0);
  });
});

describe("keys view - hide sensitive data", () => {
  let root, KeysView;

  function flush() {
    return new Promise((r) => setTimeout(r, 0));
  }

  beforeEach(async () => {
    vi.resetModules();
    sessionStorage.setItem("hide_sensitive_data", "true");

    vi.doMock("../../src/services/keys.js", () => ({
      list: vi.fn().mockResolvedValue({ keys: [buildApiKey({ isActive: true })] }),
      create: vi.fn(),
      revoke: vi.fn(),
    }));
    vi.doMock("../../src/state/tenant-context.js", () => ({
      getTenantId: vi.fn(() => null),
      onChange: vi.fn(() => () => {}),
      refresh: vi.fn().mockResolvedValue(undefined),
      getOptions: vi.fn(() => []),
      mountSelect: vi.fn(),
      unmountSelect: vi.fn(),
    }));
    vi.doMock("../../src/utils/helpers.js", () => ({
      esc: (s) => s,
      formatDate: (d) => d || "-",
      formatDateTime: (d) => d || "-",
      relativeTime: (d) => d || "-",
      showLoading: vi.fn(),
      setViewActions: vi.fn(),
      clearViewActions: vi.fn(),
      bindSortHeaders: vi.fn(() => () => {}),
      sortRows: (rows) => rows,
    }));

    const globalSelect = document.createElement("select");
    globalSelect.id = "global-tenant-select";
    document.body.appendChild(globalSelect);

    KeysView = await import("../../src/views/keys/keys.js");
    root = document.createElement("div");
    document.body.appendChild(root);
  });

  afterEach(() => {
    document.body.innerHTML = "";
    sessionStorage.clear();
  });

  it("hides revoke button in key rows when hide sensitive data is active", async () => {
    KeysView.mount(root);
    await flush();
    expect(root.querySelector(".btn-icon-danger")).toBeNull();
  });
});
