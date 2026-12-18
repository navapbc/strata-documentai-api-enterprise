import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { showPasswordSignIn } from "../../shared/e2e/helpers/login.js";

async function loginAsAdmin(page) {
  // Mock all API calls so views don't trigger a 401 → reload
  await page.route("**/v1/**", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: "{}" }),
  );

  const payload = btoa(
    JSON.stringify({ "cognito:groups": ["super-admin"], email: "admin@test.com" }),
  );
  await page.goto("/");
  await page.evaluate(
    (session) => {
      sessionStorage.setItem("documentai_console_session", session);
    },
    JSON.stringify({
      accessToken: "fake-at",
      idToken: `h.${payload}.s`,
      refreshToken: "fake-rt",
      email: "admin@test.com",
      expiresAt: Date.now() + 3600000,
    }),
  );
  await page.goto("/");
  await expect(page.locator("#main-content")).toBeVisible();
}

async function navigateTo(page, view) {
  await page.evaluate((v) => {
    location.hash = v;
  }, view);
  await page.waitForSelector("#main-content", { state: "visible" });
}

async function axeMain(page) {
  return new AxeBuilder({ page }).include("#main-content").analyze();
}

const json = (body) => ({
  status: 200,
  contentType: "application/json",
  body: JSON.stringify(body),
});

test.beforeEach(async ({ page }) => {
  await page.route(/cognito-idp\./, async (route) => {
    const target = route.request().headers()["x-amz-target"] || "";
    if (target.includes("InitiateAuth")) {
      return route.fulfill(json({ ChallengeName: "SOFTWARE_TOKEN_MFA", Session: "session-token" }));
    }
    if (target.includes("RespondToAuthChallenge")) {
      const payload = btoa(
        JSON.stringify({ "cognito:groups": ["super-admin"], email: "admin@example.com" }),
      );
      return route.fulfill(
        json({
          AuthenticationResult: {
            AccessToken: "access-token",
            IdToken: `h.${payload}.s`,
            RefreshToken: "refresh-token",
            ExpiresIn: 3600,
          },
        }),
      );
    }
    return route.fulfill(json({}));
  });
});

test("sign-in card has no accessibility violations", async ({ page }) => {
  await page.goto("/");
  await showPasswordSignIn(page);
  await expect(page.locator("#sign-in-card")).toBeVisible();
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations).toEqual([]);
});

test("sign-up card has no accessibility violations", async ({ page }) => {
  await page.goto("/");
  await showPasswordSignIn(page);
  await page.click("#show-sign-up");
  await expect(page.locator("#sign-up-card")).toBeVisible();
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations).toEqual([]);
});

test("forgot password card has no accessibility violations", async ({ page }) => {
  await page.goto("/");
  await showPasswordSignIn(page);
  await page.click("#show-forgot-password");
  await expect(page.locator("#forgot-password-card")).toBeVisible();
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations).toEqual([]);
});

test("MFA card has no accessibility violations", async ({ page }) => {
  await page.goto("/");
  await showPasswordSignIn(page);
  await page.fill("#sign-in-email", "admin@example.com");
  await page.fill("#sign-in-password", "AdminPassword123!");
  await page.click('#sign-in-form button[type="submit"]');
  await expect(page.locator("#mfa-card")).toBeVisible();
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations).toEqual([]);
});

test.describe("Authenticated views", () => {
  test.beforeEach(async ({ page }) => {
    await loginAsAdmin(page);
  });

  test("keys view has no accessibility violations", async ({ page }) => {
    await navigateTo(page, "keys");
    const results = await axeMain(page);
    expect(results.violations).toEqual([]);
  });

  test("users view has no accessibility violations", async ({ page }) => {
    await navigateTo(page, "users");
    const results = await axeMain(page);
    expect(results.violations).toEqual([]);
  });

  test("audit log view has no accessibility violations", async ({ page }) => {
    await navigateTo(page, "audit-log");
    const results = await axeMain(page);
    expect(results.violations).toEqual([]);
  });

  test("settings view has no accessibility violations", async ({ page }) => {
    await navigateTo(page, "settings");
    const results = await axeMain(page);
    expect(results.violations).toEqual([]);
  });

  test("tenants view has no accessibility violations", async ({ page }) => {
    await navigateTo(page, "tenants");
    const results = await axeMain(page);
    expect(results.violations).toEqual([]);
  });

  test("blueprints view has no accessibility violations", async ({ page }) => {
    await navigateTo(page, "blueprints");
    const results = await axeMain(page);
    expect(results.violations).toEqual([]);
  });

  test("document categories view has no accessibility violations", async ({ page }) => {
    await navigateTo(page, "doc-categories");
    const results = await axeMain(page);
    expect(results.violations).toEqual([]);
  });

  test("extraction rules view has no accessibility violations", async ({ page }) => {
    await navigateTo(page, "extraction-rules");
    const results = await axeMain(page);
    expect(results.violations).toEqual([]);
  });

  test("documents view has no accessibility violations", async ({ page }) => {
    await navigateTo(page, "documents");
    const results = await axeMain(page);
    expect(results.violations).toEqual([]);
  });

  test("document search view has no accessibility violations", async ({ page }) => {
    await navigateTo(page, "document-search");
    const results = await axeMain(page);
    expect(results.violations).toEqual([]);
  });

  test("extraction test runner view has no accessibility violations", async ({ page }) => {
    await navigateTo(page, "extraction-test-runner");
    const results = await axeMain(page);
    expect(results.violations).toEqual([]);
  });

  test("metrics view has no accessibility violations", async ({ page }) => {
    await navigateTo(page, "metrics");
    const results = await axeMain(page);
    expect(results.violations).toEqual([]);
  });

  test("usage view has no accessibility violations", async ({ page }) => {
    await navigateTo(page, "usage");
    const results = await axeMain(page);
    expect(results.violations).toEqual([]);
  });

  // On phones the usage rows are restyled as stacked grids; the explicit
  // roles in usage.js must keep them a table with column and row headers,
  // and the visual-only value labels must not leak into the cell names.
  for (const [label, width] of [
    ["desktop", 1280],
    ["phone", 390],
  ]) {
    test(`usage table with data keeps table semantics (${label})`, async ({ page }) => {
      const tenants = ["tenant-a", "tenant-b"].map((tenantId) => ({
        tenantId,
        totalRecords: 1234,
        totalPagesReceived: 5678,
        totalFileSizeBytes: 3.2e9,
        totalEstimatedCost: 12.5,
      }));
      await page.route("**/v1/admin/usage**", (route) => route.fulfill(json({ tenants })));
      await page.setViewportSize({ width, height: 844 });
      await navigateTo(page, "usage");
      await expect(page.locator(".usage-table")).toBeVisible();

      const results = await axeMain(page);
      expect(results.violations).toEqual([]);

      await expect(page.locator(".usage-table")).toMatchAriaSnapshot(`
        - table:
          - rowgroup:
            - row:
              - columnheader "Tenant"
              - columnheader "Total Documents Received"
              - columnheader "Total Pages Received"
              - columnheader "Total Uploaded File Size"
              - columnheader "Estimated Processing Cost"
          - rowgroup:
            - row:
              - rowheader "tenant-a"
              - cell "1,234"
              - cell "5,678"
              - cell "3051.8 MB"
              - cell "$12.5000"
            - row:
              - rowheader "tenant-b"
          - rowgroup:
            - row:
              - rowheader "Total"
      `);
    });
  }
});
