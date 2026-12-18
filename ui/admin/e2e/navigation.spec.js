import { test, expect } from "@playwright/test";
import { showPasswordSignIn } from "../../shared/e2e/helpers/login.js";

// Helper: inject a fake session so we bypass login
async function loginAsAdmin(page) {
  // Stub the API: a real call with the fake token gets a 401, which signs the
  // app out mid-test (e.g. when a local config.json points at a deployed API).
  await page.route("**/v1/**", (route) => route.fulfill({ json: {} }));
  await page.goto("/");
  await page.evaluate(() => {
    const payload = btoa(
      JSON.stringify({ "cognito:groups": ["super-admin"], email: "admin@test.com" }),
    );
    const fakeToken = `h.${payload}.s`;
    const session = {
      accessToken: "fake-at",
      idToken: fakeToken,
      refreshToken: "fake-rt",
      email: "admin@test.com",
      expiresAt: Date.now() + 3600000,
    };
    sessionStorage.setItem("documentai_console_session", JSON.stringify(session));
  });
  await page.goto("/");
}

async function openKeys(page) {
  await page.locator('[data-section="management"]').click();
  await expect(page.locator("#section-management")).toBeVisible();
  await page.locator('.nav-item[data-view="keys"]').click({ force: true });
  await expect(page.locator("#view-title")).toHaveText("Manage API Keys");
}

test.describe("Navigation", () => {
  test.beforeEach(async ({ page }) => {
    await loginAsAdmin(page);
    // Wait for dashboard to fully initialize (default view title set)
    await expect(page.locator("#view-title")).toHaveText("Home");
  });

  test("dashboard renders sidebar and main content", async ({ page }) => {
    await expect(page.locator(".sidebar")).toBeVisible();
    await expect(page.locator("#main-content")).toBeVisible();
    // Home hides the page header; any other view shows it.
    await openKeys(page);
    await expect(page.locator("#view-title")).toBeVisible();
  });

  test("default view is Home", async ({ page }) => {
    await expect(page.locator("#view-title")).toHaveText("Home");
    await expect(page.locator("#home-grid")).toBeVisible();
  });

  test("clicking nav items changes view title", async ({ page }) => {
    await page.locator('[data-section="management"]').click();
    await expect(page.locator("#section-management")).toBeVisible();
    await page.locator('.nav-item[data-view="tenants"]').click({ force: true });
    await expect(page.locator("#view-title")).toHaveText("Manage Tenants");
  });

  test("clicking users nav changes title", async ({ page }) => {
    await page.locator('[data-section="console-access"]').click();
    await expect(page.locator("#section-console-access")).toBeVisible();
    await page.locator('.nav-item[data-view="users"]').click({ force: true });
    await expect(page.locator("#view-title")).toHaveText("Manage Users");
  });

  test("clicking nav items mounts correct content", async ({ page }) => {
    await openKeys(page);
    await expect(page.locator("#keys-tbody")).toBeAttached();

    await page.locator('[data-section="docs"]').click();
    await expect(page.locator("#section-docs")).toBeVisible();
    await page.locator('.nav-item[data-view="documents"]').click({ force: true });
    await expect(page.locator("#documents-list")).toBeAttached();
  });

  test("view actions update on navigation", async ({ page }) => {
    await openKeys(page);
    await expect(page.locator("#view-actions button").first()).toContainText("Create Key");

    // openKeys left the API Management section open
    await page.locator('.nav-item[data-view="tenants"]').click({ force: true });
    await expect(page.locator("#view-actions button").first()).toContainText("Create Tenant");
  });

  test("previous view is unmounted on navigation", async ({ page }) => {
    await openKeys(page);
    // The stubbed API returns no rows, so tables are attached but hidden
    await expect(page.locator("#keys-table")).toBeAttached();

    await page.locator('.nav-item[data-view="tenants"]').click({ force: true });
    await expect(page.locator("#keys-table")).not.toBeAttached();
    await expect(page.locator("#tenants-table")).toBeAttached();
  });

  test("super-admin sees Users and Tenants nav items", async ({ page }) => {
    await page.locator('[data-section="console-access"]').click();
    await page.locator('[data-section="management"]').click();
    await expect(page.locator(".nav-item[data-view='users']")).toBeVisible();
    await expect(page.locator(".nav-item[data-view='tenants']")).toBeVisible();
  });

  test("sidebar sections expand on click", async ({ page }) => {
    const section = page.locator('[data-section="docs"]');
    await section.click();
    await expect(page.locator("#section-docs")).toBeVisible();
  });

  test("logout clears session and shows login", async ({ page }) => {
    await page.click("#logout-btn");
    await showPasswordSignIn(page);
    await expect(page.locator("#sign-in-form")).toBeVisible();
  });
});
