import { test, expect } from "@playwright/test";
import { JOB_ID, COMPLETED_DOC, previewDataUrl } from "../../shared/e2e/fixtures/recording/w2-document.js";
import { hoverFields, expectBboxOverlay } from "../../shared/e2e/helpers/document-viewer.js";

// ---------------------------------------------------------------------------
// Scripted, re-generatable DEMO VIDEO of the DocumentAI demo UI.
//
// This is the browser analog of a VHS terminal recording: it drives the real
// SPA (login -> upload -> extraction results with bounding-box overlay) but
// mocks EVERY network dependency (config.json, Cognito, the API) so it runs
// offline, deterministically, with no credentials or deployed infra. Playwright
// records a .webm per run (see playwright.video.config.js).
// ---------------------------------------------------------------------------

const HISTORY = {
  documents: [
    { jobId: "hist-1", fileName: "invoice-4471.pdf", processStatus: "success",
      matchedBlueprint: "Invoice", createdAt: "2026-07-16T15:10:00Z" },
    { jobId: "hist-2", fileName: "drivers-license.jpg", processStatus: "success",
      matchedBlueprint: "US Driver License", createdAt: "2026-07-16T14:30:00Z" },
    { jobId: "hist-3", fileName: "receipt-scan.png", processStatus: "no_custom_blueprint_matched",
      createdAt: "2026-07-15T22:05:00Z" },
  ],
};

// ---------------------------------------------------------------------------

test("demo walkthrough: login -> upload -> extraction with bounding boxes", async ({
  page,
}) => {
  const json = (body) => ({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(body),
  });

  // --- config.json: no Google SSO, dummy Cognito ids ------------------------
  await page.route("**/config.json", (route) =>
    route.fulfill(
      json({
        api_endpoint: { value: "https://api.demo.local" },
        cognito_user_pool_id: { value: "us-east-1_DEMO00000" },
        cognito_client_id: { value: "democlientid0000000000000" },
        cognito_domain: { value: null },
        cognito_google_enabled: { value: false },
      }),
    ),
  );

  // --- API: history, upload, poll (started -> success), preview -------------
  let getCalls = 0;
  let uploaded = false;
  await page.route("**/v1/demo/documents**", async (route) => {
    const req = route.request();
    const url = req.url();

    if (req.method() === "POST") {
      uploaded = true;
      return route.fulfill(json({ jobId: JOB_ID }));
    }
    if (url.includes("/preview")) {
      return route.fulfill(json({ url: previewDataUrl() }));
    }
    if (url.includes(`/documents/${JOB_ID}`)) {
      // First poll shows "Processing", second returns the finished result.
      getCalls += 1;
      if (getCalls < 2) {
        return route.fulfill(json({ jobId: JOB_ID, processStatus: "started" }));
      }
      return route.fulfill(json(COMPLETED_DOC));
    }
    // GET /v1/demo/documents -> history list (include uploaded doc once it exists)
    const docs = uploaded
      ? [{ jobId: JOB_ID, fileName: "employee-w2-2025.png", processStatus: "success",
          matchedBlueprint: "W-2", createdAt: new Date().toISOString() }, ...HISTORY.documents]
      : HISTORY.documents;
    return route.fulfill(json({ ...HISTORY, documents: docs }));
  });

  // PNG/PDF/JPEG uploads go through a presigned S3 POST (see services/documents.js),
  // so the generic POST handler above never sees them. Registered after it, so it
  // takes precedence. Same mock as e2e-trailer/trailer-demo.spec.js.
  await page.route("**/v1/demo/documents/presigned-url", (route) =>
    route.fulfill(
      json({
        uploadUrl: "https://s3.demo.local/upload",
        fields: { key: `uploads/${JOB_ID}` },
        jobId: JOB_ID,
      }),
    ),
  );
  await page.route("https://s3.demo.local/**", (route) => {
    uploaded = true;
    return route.fulfill({ status: 204, body: "" });
  });

  // === 1. Login ===========================================================
  const payload = btoa(JSON.stringify({ "cognito:groups": [], email: "demo@example.com" }));
  await page.goto("/");
  await page.evaluate(() => sessionStorage.clear());
  await page.goto("/");
  await page.locator("#sign-in-email").fill("demo@example.com");
  await page.locator("#sign-in-password").fill("••••••••••••");
  await page.evaluate((p) => {
    sessionStorage.setItem("documentai_console_session", JSON.stringify({
      accessToken: "fake-at", idToken: `h.${p}.s`, refreshToken: "fake-rt",
      email: "demo@example.com", expiresAt: Date.now() + 3600000,
    }));
  }, payload);
  await page.goto("/");

  // === 3. Upload view ======================================================
  await expect(page.locator("#demo-dropzone")).toBeVisible();
  await expect(page.locator("#demo-history-list .demo-history-item").first()).toBeVisible();
  await page.waitForTimeout(900);

  // Attach the sample document (a lightweight PNG buffer; contents are
  // irrelevant since the API result is mocked).
  const png = Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
    "base64",
  );
  await page.setInputFiles("#demo-file-input", {
    name: "employee-w2-2025.png",
    mimeType: "image/png",
    buffer: png,
  });
  await expect(page.locator("#demo-run-btn")).toBeEnabled();
  await page.waitForTimeout(700);

  // === 4. Run extraction ===================================================
  await page.click("#demo-run-btn");
  await page.mouse.move(0, 0);
  await expect(page.locator("#demo-elapsed")).toBeVisible();

  // === 5. Results + bounding-box overlay ===================================
  await expect(page.locator("#demo-results .extracted-data-table")).toBeVisible({ timeout: 30_000 });
  await expectBboxOverlay(page, expect, "#demo-preview-panel .bbox-overlay rect");
  await page.waitForTimeout(1200);

  // === 6. Show the field <-> box linking (a key selling point) =============
  const rows = page.locator("#demo-results tr[data-field]");
  const n = Math.min(await rows.count(), 4);
  const fieldNames = [];
  for (let i = 0; i < n; i++) {
    fieldNames.push(await rows.nth(i).getAttribute("data-field"));
  }
  await hoverFields(page, fieldNames, "#demo-results tr[data-field]");
  await page.waitForTimeout(1200);
});
