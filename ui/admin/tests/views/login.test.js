import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { STORAGE_KEY, HIDE_SENSITIVE_DATA_KEY } from "../../../shared/utils/session.js";
import { buildToken } from "../factories.js";

let LoginView, Auth, mockSession, token;

const TEST_EMAIL = "user@example.com";
const TEST_PASSWORD = "TestPass123!";

function flush() {
  return new Promise((r) => setTimeout(r, 0));
}

function submitSignIn(root, email = TEST_EMAIL, password = TEST_PASSWORD) {
  root.querySelector("#sign-in-email").value = email;
  root.querySelector("#sign-in-password").value = password;
  root.querySelector("#sign-in-form").dispatchEvent(new Event("submit", { cancelable: true }));
}

function submitSignUp(
  root,
  email = TEST_EMAIL,
  password = TEST_PASSWORD,
  confirmPassword = password,
) {
  root.querySelector("#sign-up-email").value = email;
  root.querySelector("#sign-up-password").value = password;
  root.querySelector("#sign-up-password-confirm").value = confirmPassword;
  root.querySelector("#sign-up-form").dispatchEvent(new Event("submit", { cancelable: true }));
}

function submitForgot(root, email = TEST_EMAIL) {
  root.querySelector("#forgot-email").value = email;
  root
    .querySelector("#forgot-password-form")
    .dispatchEvent(new Event("submit", { cancelable: true }));
}

function submitReset(root, code, newPassword, confirmPassword = newPassword) {
  root.querySelector("#reset-code").value = code;
  root.querySelector("#reset-new-password").value = newPassword;
  root.querySelector("#reset-confirm-password").value = confirmPassword;
  root
    .querySelector("#reset-password-form")
    .dispatchEvent(new Event("submit", { cancelable: true }));
}

function submitMfa(root, code) {
  root.querySelector("#mfa-code").value = code;
  root.querySelector("#mfa-form").dispatchEvent(new Event("submit", { cancelable: true }));
}

function submitMfaSetup(root, code) {
  root.querySelector("#mfa-setup-code").value = code;
  root.querySelector("#mfa-setup-form").dispatchEvent(new Event("submit", { cancelable: true }));
}

function submitConfirm(root, code) {
  root.querySelector("#confirm-code").value = code;
  root.querySelector("#confirm-form").dispatchEvent(new Event("submit", { cancelable: true }));
}

function goToForgot(root) {
  root.querySelector("#show-forgot-password").click();
}

function goToSignUp(root) {
  root.querySelector("#show-sign-up").click();
}

async function goToReset(root) {
  goToForgot(root);
  submitForgot(root);
  await flush();
}

describe("login view", () => {
  let root;

  beforeEach(async () => {
    vi.resetModules();
    token = buildToken();

    Auth = {
      signIn: vi.fn(),
      signUp: vi.fn().mockResolvedValue({}),
      confirmSignUp: vi.fn().mockResolvedValue({}),
      signOut: vi.fn(),
      associateSoftwareToken: vi
        .fn()
        .mockResolvedValue({ Session: "new-sess", SecretCode: "JBSWY3DPEHPK3PXP" }),
      respondToMfaChallenge: vi.fn().mockResolvedValue(token),
      verifySoftwareToken: vi.fn().mockResolvedValue(token),
      forgotPassword: vi.fn().mockResolvedValue({}),
      confirmForgotPassword: vi.fn().mockResolvedValue({}),
      initiateOtpSignIn: vi.fn().mockResolvedValue({ session: "otp-sess-1" }),
      respondToOtpChallenge: vi.fn(),
      configure: vi.fn(),
    };
    vi.doMock("../../../shared/services/auth.js", () => Auth);

    mockSession = {
      save: vi.fn(),
      clear: vi.fn(),
      get: vi.fn(),
      STORAGE_KEY,
      HIDE_SENSITIVE_DATA_KEY,
    };
    vi.doMock("../../../shared/utils/session.js", () => mockSession);
    vi.doMock("qrcode", () => ({ default: { toCanvas: vi.fn().mockResolvedValue(undefined) } }));

    LoginView = await import("../../src/views/login/login.js");
    root = document.createElement("div");
    document.body.appendChild(root);
  });

  afterEach(() => {
    document.body.innerHTML = "";
  });

  // --- Sign In ---

  it("hides the one-time code option unless otpEnabled", () => {
    LoginView.mount(root);
    expect(root.querySelector("#otp-sign-in-section").classList.contains("hidden")).toBe(true);
  });

  it("shows the one-time code option when otpEnabled", () => {
    LoginView.mount(root, { otpEnabled: true });
    expect(root.querySelector("#otp-sign-in-section").classList.contains("hidden")).toBe(false);
  });

  it("successful sign-in saves session and calls onLogin", async () => {
    Auth.signIn.mockResolvedValue(token);
    const onLogin = vi.fn();
    LoginView.onLoginSuccess(onLogin);
    LoginView.mount(root);

    submitSignIn(root);
    await flush();

    expect(mockSession.save).toHaveBeenCalledWith(
      expect.objectContaining({ email: TEST_EMAIL, accessToken: token.accessToken }),
    );
    expect(onLogin).toHaveBeenCalled();
  });

  it("shows MFA card on SOFTWARE_TOKEN_MFA challenge", async () => {
    Auth.signIn.mockResolvedValue({ challenge: "SOFTWARE_TOKEN_MFA", session: "sess" });
    LoginView.mount(root);

    submitSignIn(root);
    await flush();

    expect(root.querySelector("#mfa-card").classList.contains("hidden")).toBe(false);
    expect(root.querySelector("#sign-in-card").classList.contains("hidden")).toBe(true);
  });

  it("shows MFA setup card on MFA_SETUP challenge", async () => {
    Auth.signIn.mockResolvedValue({ challenge: "MFA_SETUP", session: "setup-sess" });
    LoginView.mount(root);

    submitSignIn(root);
    await flush();

    expect(root.querySelector("#mfa-setup-card").classList.contains("hidden")).toBe(false);
    expect(Auth.associateSoftwareToken).toHaveBeenCalledWith("setup-sess");
    expect(root.querySelector("#mfa-secret-code").textContent).toBe("JBSWY3DPEHPK3PXP");
  });

  it("shows error on NotAuthorizedException", async () => {
    Auth.signIn.mockRejectedValue({ code: "NotAuthorizedException", message: "bad" });
    LoginView.mount(root);

    submitSignIn(root);
    await flush();

    const error = root.querySelector("#sign-in-error");
    expect(error.classList.contains("hidden")).toBe(false);
    expect(error.textContent).toBe("Incorrect email or password");
  });

  it("shows error on UserNotFoundException", async () => {
    Auth.signIn.mockRejectedValue({ code: "UserNotFoundException", message: "no" });
    LoginView.mount(root);

    submitSignIn(root, "ghost@co.com");
    await flush();

    expect(root.querySelector("#sign-in-error").textContent).toBe("Incorrect email or password");
  });

  it("shows error on ResourceNotFoundException", async () => {
    Auth.signIn.mockRejectedValue({ code: "ResourceNotFoundException", message: "no pool" });
    LoginView.mount(root);

    submitSignIn(root);
    await flush();

    expect(root.querySelector("#sign-in-error").textContent).toContain("Service not configured");
  });

  // --- MFA Verify ---

  it("MFA verify submits code and saves session", async () => {
    Auth.signIn.mockResolvedValue({ challenge: "SOFTWARE_TOKEN_MFA", session: "mfa-sess" });
    const onLogin = vi.fn();
    LoginView.onLoginSuccess(onLogin);
    LoginView.mount(root);

    submitSignIn(root);
    await flush();

    submitMfa(root, "123456");
    await flush();

    expect(Auth.respondToMfaChallenge).toHaveBeenCalledWith("mfa-sess", "123456", TEST_EMAIL);
    expect(mockSession.save).toHaveBeenCalled();
    expect(onLogin).toHaveBeenCalled();
  });

  it("MFA verify shows error on CodeMismatchException", async () => {
    Auth.signIn.mockResolvedValue({ challenge: "SOFTWARE_TOKEN_MFA", session: "s" });
    Auth.respondToMfaChallenge.mockRejectedValue({ code: "CodeMismatchException", message: "bad" });
    LoginView.mount(root);

    submitSignIn(root);
    await flush();

    submitMfa(root, "000000");
    await flush();

    expect(root.querySelector("#mfa-error").textContent).toBe("Invalid code. Please try again.");
  });

  // --- MFA Setup Verify ---

  it("MFA setup verify submits code and saves session", async () => {
    Auth.signIn.mockResolvedValue({ challenge: "MFA_SETUP", session: "setup-sess" });
    const onLogin = vi.fn();
    LoginView.onLoginSuccess(onLogin);
    LoginView.mount(root);

    submitSignIn(root);
    await flush();

    submitMfaSetup(root, "654321");
    await flush();

    expect(Auth.verifySoftwareToken).toHaveBeenCalledWith("new-sess", "654321", TEST_EMAIL);
    expect(mockSession.save).toHaveBeenCalled();
    expect(onLogin).toHaveBeenCalled();
  });

  it("MFA setup cancel resets to sign-in", () => {
    LoginView.mount(root);

    root.querySelector("#mfa-setup-card").classList.remove("hidden");
    root.querySelector("#sign-in-card").classList.add("hidden");
    root.querySelector("#mfa-setup-cancel").click();

    expect(root.querySelector("#sign-in-card").classList.contains("hidden")).toBe(false);
    expect(root.querySelector("#mfa-setup-card").classList.contains("hidden")).toBe(true);
  });

  // --- Sign Up ---

  it("sign-up submits and shows confirm card", async () => {
    LoginView.mount(root);
    goToSignUp(root);

    submitSignUp(root);
    await flush();

    expect(Auth.signUp).toHaveBeenCalledWith(TEST_EMAIL, TEST_PASSWORD);
    expect(root.querySelector("#confirm-card").classList.contains("hidden")).toBe(false);
    expect(root.querySelector("#confirm-email-display").textContent).toBe(TEST_EMAIL);
  });

  it("sign-up shows error on password mismatch", async () => {
    LoginView.mount(root);
    goToSignUp(root);

    submitSignUp(root, TEST_EMAIL, "Pass1", "Pass2");
    await flush();

    expect(Auth.signUp).not.toHaveBeenCalled();
    const error = root.querySelector("#sign-up-error");
    expect(error.classList.contains("hidden")).toBe(false);
    expect(error.textContent).toBe("Passwords do not match");
  });

  it("sign-up shows error on InvalidPasswordException", async () => {
    Auth.signUp.mockRejectedValue({ code: "InvalidPasswordException", message: "too short" });
    LoginView.mount(root);
    goToSignUp(root);

    submitSignUp(root, TEST_EMAIL, "short");
    await flush();

    expect(root.querySelector("#sign-up-error").textContent).toBe(
      "Password must be at least 12 characters",
    );
  });

  // --- Confirm Sign Up ---

  it("confirm submits code and signs in", async () => {
    Auth.signIn.mockResolvedValue(token);
    const onLogin = vi.fn();
    LoginView.onLoginSuccess(onLogin);
    LoginView.mount(root);

    goToSignUp(root);
    submitSignUp(root);
    await flush();

    submitConfirm(root, "123456");
    await flush();

    expect(Auth.confirmSignUp).toHaveBeenCalledWith(TEST_EMAIL, "123456");
    expect(Auth.signIn).toHaveBeenCalledWith(TEST_EMAIL, TEST_PASSWORD);
    expect(onLogin).toHaveBeenCalled();
  });

  it("confirm shows error on bad code", async () => {
    Auth.confirmSignUp.mockRejectedValue({ code: "CodeMismatchException", message: "bad" });
    LoginView.mount(root);

    goToSignUp(root);
    submitSignUp(root);
    await flush();

    submitConfirm(root, "000000");
    await flush();

    expect(root.querySelector("#confirm-error").classList.contains("hidden")).toBe(false);
  });

  it("confirm ignores a repeat submit while the first is in flight", async () => {
    let resolveConfirm;
    Auth.confirmSignUp.mockReturnValue(new Promise((r) => (resolveConfirm = r)));
    Auth.signIn.mockResolvedValue(token);
    LoginView.mount(root);

    goToSignUp(root);
    submitSignUp(root);
    await flush();

    submitConfirm(root, "123456");
    submitConfirm(root, "123456");
    const button = root.querySelector("#confirm-form button[type='submit']");
    expect(button.disabled).toBe(true);
    expect(button.textContent).toBe("Confirming...");
    expect(Auth.confirmSignUp).toHaveBeenCalledTimes(1);

    resolveConfirm({});
    await flush();
    expect(button.disabled).toBe(false);
    expect(button.textContent).toBe("Confirm");
  });

  // --- UI toggles ---

  it("show-sign-up toggles cards", () => {
    LoginView.mount(root);
    goToSignUp(root);
    expect(root.querySelector("#sign-in-card").classList.contains("hidden")).toBe(true);
    expect(root.querySelector("#sign-up-card").classList.contains("hidden")).toBe(false);
  });

  it("show-sign-in toggles back", () => {
    LoginView.mount(root);
    goToSignUp(root);
    root.querySelector("#show-sign-in").click();
    expect(root.querySelector("#sign-in-card").classList.contains("hidden")).toBe(false);
    expect(root.querySelector("#sign-up-card").classList.contains("hidden")).toBe(true);
  });

  it("show-password toggles input type", () => {
    LoginView.mount(root);
    const btn = root.querySelector(".show-password");
    const input = root.querySelector("#sign-in-password");

    btn.click();
    expect(input.type).toBe("text");
    expect(btn.textContent).toBe("Hide password");

    btn.click();
    expect(input.type).toBe("password");
    expect(btn.textContent).toBe("Show password");
  });

  it("unmount clears root", () => {
    LoginView.mount(root);
    LoginView.unmount(root);
    expect(root.children.length).toBe(0);
  });

  // --- OTP sign-in ---

  async function goToOtpVerify(root) {
    LoginView.mount(root, { otpEnabled: true });
    root.querySelector("#show-otp-sign-in").click();
    root.querySelector("#otp-email").value = TEST_EMAIL;
    root
      .querySelector("#otp-request-form")
      .dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
  }

  function submitOtp(root, code) {
    root.querySelector("#otp-code").value = code;
    root.querySelector("#otp-verify-form").dispatchEvent(new Event("submit", { cancelable: true }));
  }

  it("one-time code option carries the sign-in email across", () => {
    LoginView.mount(root, { otpEnabled: true });
    root.querySelector("#sign-in-email").value = TEST_EMAIL;
    root.querySelector("#show-otp-sign-in").click();
    expect(root.querySelector("#otp-email").value).toBe(TEST_EMAIL);
  });

  it("one-time code option leaves its email alone when sign-in email is blank", () => {
    LoginView.mount(root, { otpEnabled: true });
    root.querySelector("#otp-email").value = "typed@example.com";
    root.querySelector("#show-otp-sign-in").click();
    expect(root.querySelector("#otp-email").value).toBe("typed@example.com");
  });

  it.each([
    "",
    "example@example",
    "example@example.com123",
    "example@example.c",
    "not-an-email",
    "a b@example.com",
    "a@@example.com",
  ])("OTP request rejects %j without calling Cognito", async (value) => {
    LoginView.mount(root, { otpEnabled: true });
    root.querySelector("#show-otp-sign-in").click();
    root.querySelector("#otp-email").value = value;
    root
      .querySelector("#otp-request-form")
      .dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();

    expect(Auth.initiateOtpSignIn).not.toHaveBeenCalled();
    expect(root.querySelector("#otp-request-error").classList.contains("hidden")).toBe(false);
    expect(root.querySelector("#otp-request-card").classList.contains("hidden")).toBe(false);
  });

  it.each(["user@example.com", "first.last+tag@sub.example.org", "user@example.xn--p1ai"])(
    "OTP request accepts %j",
    async (value) => {
      LoginView.mount(root, { otpEnabled: true });
      root.querySelector("#show-otp-sign-in").click();
      root.querySelector("#otp-email").value = value;
      root
        .querySelector("#otp-request-form")
        .dispatchEvent(new Event("submit", { cancelable: true }));
      await flush();
      expect(Auth.initiateOtpSignIn).toHaveBeenCalledWith(value);
    },
  );

  async function requestOtp(root, email = TEST_EMAIL) {
    LoginView.mount(root, { otpEnabled: true });
    root.querySelector("#show-otp-sign-in").click();
    root.querySelector("#otp-email").value = email;
    root
      .querySelector("#otp-request-form")
      .dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
  }

  it("OTP request for an unconfirmed account asks the user to confirm their email", async () => {
    Auth.initiateOtpSignIn.mockRejectedValueOnce({
      code: "UserNotConfirmedException",
      message: "x",
    });
    await requestOtp(root);
    expect(root.querySelector("#otp-request-error").textContent).toBe(
      "Please confirm your email first",
    );
  });

  it("OTP request for an account that cannot use codes says so", async () => {
    Auth.initiateOtpSignIn.mockRejectedValueOnce({ code: "NotAuthorizedException", message: "x" });
    await requestOtp(root);
    expect(root.querySelector("#otp-request-error").textContent).toContain(
      "Email codes aren't available",
    );
  });

  it("login error messages are announced to screen readers", () => {
    LoginView.mount(root, { otpEnabled: true });
    const errors = root.querySelectorAll("p.error");
    expect(errors.length).toBeGreaterThan(0);
    errors.forEach((el) => expect(el.getAttribute("role")).toBe("alert"));
  });

  it("moving between cards moves focus to the new card's heading", () => {
    LoginView.mount(root, { otpEnabled: true });
    document.body.appendChild(root);
    root.querySelector("#show-otp-sign-in").click();
    expect(document.activeElement).toBe(root.querySelector("#otp-request-card h1"));
    root.querySelector("#otp-back-to-sign-in").click();
    expect(document.activeElement).toBe(root.querySelector("#sign-in-card h1"));
  });

  it("OTP request shows the verify card", async () => {
    await goToOtpVerify(root);
    expect(Auth.initiateOtpSignIn).toHaveBeenCalledWith(TEST_EMAIL);
    expect(root.querySelector("#otp-verify-card").classList.contains("hidden")).toBe(false);
  });

  it("wrong OTP code shows attempts remaining, clears the field and reuses the new session", async () => {
    Auth.respondToOtpChallenge
      .mockResolvedValueOnce({ session: "otp-sess-2", challenge: "CUSTOM_CHALLENGE" })
      .mockResolvedValueOnce({ session: "otp-sess-3", challenge: "CUSTOM_CHALLENGE" });
    await goToOtpVerify(root);

    submitOtp(root, "000000");
    await flush();
    const error = root.querySelector("#otp-verify-error");
    expect(error.textContent).toBe("Invalid code. 2 attempts remaining.");
    expect(root.querySelector("#otp-code").value).toBe("");

    submitOtp(root, "111111");
    await flush();
    expect(Auth.respondToOtpChallenge).toHaveBeenLastCalledWith("otp-sess-2", "111111", TEST_EMAIL);
    expect(error.textContent).toBe("Invalid code. 1 attempt remaining.");
  });

  it("use a different email returns to the request card and starts a fresh session", async () => {
    Auth.respondToOtpChallenge.mockResolvedValueOnce({
      session: "otp-sess-2",
      challenge: "CUSTOM_CHALLENGE",
    });
    await goToOtpVerify(root);
    submitOtp(root, "000000");
    await flush();

    root.querySelector("#otp-use-different-email").click();

    expect(root.querySelector("#otp-verify-card").classList.contains("hidden")).toBe(true);
    expect(root.querySelector("#otp-request-card").classList.contains("hidden")).toBe(false);
    expect(root.querySelector("#otp-email").value).toBe(TEST_EMAIL);
    expect(root.querySelector("#otp-verify-error").classList.contains("hidden")).toBe(true);

    // a new request starts a fresh attempt count
    Auth.respondToOtpChallenge.mockResolvedValueOnce({
      session: "otp-sess-3",
      challenge: "CUSTOM_CHALLENGE",
    });
    root
      .querySelector("#otp-request-form")
      .dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    submitOtp(root, "111111");
    await flush();
    expect(root.querySelector("#otp-verify-error").textContent).toBe(
      "Invalid code. 2 attempts remaining.",
    );
  });

  it("correct OTP code saves the session and calls onLogin", async () => {
    Auth.respondToOtpChallenge.mockResolvedValue(token);
    const onLogin = vi.fn();
    LoginView.onLoginSuccess(onLogin);
    await goToOtpVerify(root);

    submitOtp(root, "123456");
    await flush();

    expect(mockSession.save).toHaveBeenCalledWith(expect.objectContaining({ email: TEST_EMAIL }));
    expect(onLogin).toHaveBeenCalled();
  });

  // --- Forgot Password ---

  it("forgot-password rejects a malformed email without calling Cognito", async () => {
    LoginView.mount(root);
    goToForgot(root);
    submitForgot(root, "example@example");
    await flush();

    expect(Auth.forgotPassword).not.toHaveBeenCalled();
    expect(root.querySelector("#forgot-password-error").textContent).toBe(
      "Enter a valid email address",
    );
  });

  it("forgot-password link carries the sign-in email across", () => {
    LoginView.mount(root);
    root.querySelector("#sign-in-email").value = TEST_EMAIL;
    goToForgot(root);
    expect(root.querySelector("#forgot-email").value).toBe(TEST_EMAIL);
  });

  it("forgot-password link shows forgot card", () => {
    LoginView.mount(root);
    goToForgot(root);
    expect(root.querySelector("#sign-in-card").classList.contains("hidden")).toBe(true);
    expect(root.querySelector("#forgot-password-card").classList.contains("hidden")).toBe(false);
  });

  it("forgot-password back link returns to sign-in", () => {
    LoginView.mount(root);
    goToForgot(root);
    root.querySelector("#forgot-back-to-sign-in").click();
    expect(root.querySelector("#forgot-password-card").classList.contains("hidden")).toBe(true);
    expect(root.querySelector("#sign-in-card").classList.contains("hidden")).toBe(false);
  });

  it("forgot-password submit sends code and shows reset card", async () => {
    LoginView.mount(root);
    await goToReset(root);

    expect(Auth.forgotPassword).toHaveBeenCalledWith(TEST_EMAIL);
    expect(root.querySelector("#forgot-password-card").classList.contains("hidden")).toBe(true);
    expect(root.querySelector("#reset-password-card").classList.contains("hidden")).toBe(false);
  });

  it("forgot-password shows error on empty email", async () => {
    LoginView.mount(root);
    goToForgot(root);

    submitForgot(root, "");
    await flush();

    expect(Auth.forgotPassword).not.toHaveBeenCalled();
    const error = root.querySelector("#forgot-password-error");
    expect(error.classList.contains("hidden")).toBe(false);
    expect(error.textContent).toBe("Email is required");
  });

  it("forgot-password hides user-not-found (no user enumeration)", async () => {
    Auth.forgotPassword.mockRejectedValue({ code: "UserNotFoundException", message: "no" });
    LoginView.mount(root);
    await goToReset(root);

    expect(root.querySelector("#reset-password-card").classList.contains("hidden")).toBe(false);
  });

  it("forgot-password shows rate limit error", async () => {
    Auth.forgotPassword.mockRejectedValue({ code: "LimitExceededException", message: "too many" });
    LoginView.mount(root);
    goToForgot(root);

    submitForgot(root);
    await flush();

    const error = root.querySelector("#forgot-password-error");
    expect(error.classList.contains("hidden")).toBe(false);
    expect(error.textContent).toContain("Too many attempts");
  });

  // --- Reset Password ---

  it("reset-password submits code + new password and signs in", async () => {
    Auth.signIn.mockResolvedValue(token);
    const onLogin = vi.fn();
    LoginView.onLoginSuccess(onLogin);
    LoginView.mount(root);

    await goToReset(root);

    const newPassword = "NewStrongPass1!";
    submitReset(root, "123456", newPassword);
    await flush();

    expect(Auth.confirmForgotPassword).toHaveBeenCalledWith(TEST_EMAIL, "123456", newPassword);
    expect(Auth.signIn).toHaveBeenCalledWith(TEST_EMAIL, newPassword);
    expect(onLogin).toHaveBeenCalled();
  });

  it("reset-password shows error on password mismatch", async () => {
    LoginView.mount(root);
    await goToReset(root);

    submitReset(root, "123456", "Pass1", "Pass2");
    await flush();

    expect(Auth.confirmForgotPassword).not.toHaveBeenCalled();
    const error = root.querySelector("#reset-password-error");
    expect(error.classList.contains("hidden")).toBe(false);
    expect(error.textContent).toBe("Passwords do not match");
  });

  it("reset-password shows error on expired code", async () => {
    Auth.confirmForgotPassword.mockRejectedValue({
      code: "ExpiredCodeException",
      message: "expired",
    });
    LoginView.mount(root);
    await goToReset(root);

    submitReset(root, "000000", TEST_PASSWORD);
    await flush();

    const error = root.querySelector("#reset-password-error");
    expect(error.classList.contains("hidden")).toBe(false);
    expect(error.textContent).toContain("Invalid or expired code");
  });
});
