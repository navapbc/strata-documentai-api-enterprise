import * as Auth from "../../services/auth.js";
import { COGNITO_REGION } from "../../services/auth.js";
import * as Session from "../../utils/session.js";
import { PRESENTATION_MODE_KEY } from "../../utils/session.js";
import { tpl } from "../../utils/tpl.js";
import html from "./login.html";

const tmpl = tpl(html);

let _onLogin = null;
let _pendingEmail = null;
let _mfaSession = null;
let _otpSession = null;
let _otpAttempts = 0;

// Must match the attempt limit in the define-challenge Lambda
// (infra/modules/identity-provider/main.tf, otp_define: len(session) >= 3).
const OTP_MAX_ATTEMPTS = 3;
let _root = null;
let _config = null;

export function onLoginSuccess(callback) {
  _onLogin = callback;
}

/**
 * @param {Element} root
 * @param {object} config
 * @param {string}  config.appName              - Header title text
 * @param {string}  config.loginIntro            - Intro text on sign-in card
 * @param {string}  config.signUpIntro           - Intro text on create account card
 * @param {string}  config.createAccountText     - Footer link text, e.g. "New here?"
 * @param {Element} config.marketingPanel        - DOM node to inject into the right panel (optional)
 * @param {boolean} config.showPresentationMode  - Show the hide-sensitive-data toggle
 * @param {object}  config.QRCode               - qrcode library (pass QRCode from app wrapper)
 * @param {boolean} config.googleEnabled
 * @param {boolean} config.otpEnabled           - Show the email one-time-code sign-in option
 * @param {string}  config.cognitoDomain
 * @param {string}  config.cognitoClientId
 * @param {string}  config.redirectUri
 */
export function mount(root, config = {}) {
  _root = root;
  _config = config;

  if (config.showPresentationMode) {
    sessionStorage.removeItem(PRESENTATION_MODE_KEY);
  }

  root.replaceChildren(tmpl());

  // App-specific text
  root.querySelector("#login-app-name").textContent = config.appName ?? "";
  root.querySelector("#login-intro").textContent = config.loginIntro ?? "";
  root.querySelector("#sign-up-intro").textContent = config.signUpIntro ?? "";

  const createAccountLink = root.querySelector("#sign-in-create-account-link");
  if (config.createAccountText) {
    createAccountLink.textContent = `${config.createAccountText} `;
    const a = document.createElement("a");
    a.href = "#";
    a.id = "show-sign-up";
    a.textContent = "Create account";
    createAccountLink.appendChild(a);
    createAccountLink.appendChild(document.createTextNode("."));
  } else {
    createAccountLink.remove();
  }

  // Marketing panel
  if (config.marketingPanel) {
    root.querySelector("#login-panel-right").appendChild(config.marketingPanel);
  }

  // Presentation mode toggle
  if (config.showPresentationMode) {
    root.querySelector("#presentation-mode-row").classList.remove("hidden");
  }

  // Email one-time-code sign-in
  if (config.otpEnabled) {
    root.querySelector("#otp-sign-in-section").classList.remove("hidden");
  }

  // Google SSO tabs
  if (config.googleEnabled && config.cognitoDomain) {
    root.querySelector("#login-tabs").classList.remove("hidden");
    root.querySelector("#login-tab-google").classList.remove("hidden");
    root.querySelector("#login-tab-password").classList.add("hidden");

    root
      .querySelector("#google-sso-btn")
      .addEventListener("click", handleGoogleSignIn);

    root.querySelectorAll(".login-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        root
          .querySelectorAll(".login-tab")
          .forEach((t) => t.classList.remove("active"));
        tab.classList.add("active");
        const target = tab.dataset.tab;
        root
          .querySelector("#login-tab-google")
          .classList.toggle("hidden", target !== "google");
        root
          .querySelector("#login-tab-password")
          .classList.toggle("hidden", target !== "password");
      });
    });
  }

  root.querySelector("#sign-in-form").addEventListener("submit", handleSignIn);
  root.querySelector("#sign-up-form").addEventListener("submit", handleSignUp);
  root.querySelector("#confirm-form").addEventListener("submit", handleConfirm);
  root.querySelector("#mfa-form").addEventListener("submit", handleMfaVerify);
  root
    .querySelector("#mfa-setup-form")
    .addEventListener("submit", handleMfaSetupVerify);
  root
    .querySelector("#mfa-setup-cancel")
    .addEventListener("click", () => reset());

  root.querySelector("#show-sign-up")?.addEventListener("click", (e) => {
    e.preventDefault();
    root.querySelector("#sign-in-card").classList.add("hidden");
    root.querySelector("#sign-up-card").classList.remove("hidden");
  });

  root.querySelector("#show-sign-in").addEventListener("click", (e) => {
    e.preventDefault();
    root.querySelector("#sign-up-card").classList.add("hidden");
    root.querySelector("#confirm-card").classList.add("hidden");
    root.querySelector("#forgot-password-card").classList.add("hidden");
    root.querySelector("#reset-password-card").classList.add("hidden");
    root.querySelector("#sign-in-card").classList.remove("hidden");
  });

  root.querySelector("#show-forgot-password").addEventListener("click", (e) => {
    e.preventDefault();
    carryEmail(root, "#forgot-email");
    root.querySelector("#sign-in-card").classList.add("hidden");
    root.querySelector("#forgot-password-card").classList.remove("hidden");
  });

  root
    .querySelector("#forgot-back-to-sign-in")
    .addEventListener("click", (e) => {
      e.preventDefault();
      root.querySelector("#forgot-password-card").classList.add("hidden");
      root.querySelector("#sign-in-card").classList.remove("hidden");
    });

  root
    .querySelector("#forgot-password-form")
    .addEventListener("submit", handleForgotPassword);
  root
    .querySelector("#reset-password-form")
    .addEventListener("submit", handleResetPassword);

  root.querySelector("#show-otp-sign-in").addEventListener("click", () => {
    carryEmail(root, "#otp-email");
    root.querySelector("#sign-in-card").classList.add("hidden");
    root.querySelector("#otp-request-card").classList.remove("hidden");
  });
  root.querySelector("#otp-back-to-sign-in").addEventListener("click", (e) => {
    e.preventDefault();
    root.querySelector("#otp-request-card").classList.add("hidden");
    root.querySelector("#sign-in-card").classList.remove("hidden");
  });
  root
    .querySelector("#otp-use-different-email")
    .addEventListener("click", (e) => {
      e.preventDefault();
      _otpSession = null;
      _otpAttempts = 0;
      root.querySelector("#otp-code").value = "";
      root.querySelector("#otp-verify-error").classList.add("hidden");
      root.querySelector("#otp-verify-card").classList.add("hidden");
      root.querySelector("#otp-request-card").classList.remove("hidden");
      root.querySelector("#otp-email").focus();
    });
  root
    .querySelector("#otp-request-form")
    .addEventListener("submit", handleOtpRequest);
  root
    .querySelector("#otp-verify-form")
    .addEventListener("submit", handleOtpVerify);

  root.querySelectorAll(".show-password").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = root.querySelector(`#${btn.dataset.target}`);
      if (!input) {
        return;
      }
      const showing = input.type === "text";
      input.type = showing ? "password" : "text";
      btn.textContent = showing ? "Show password" : "Hide password";
    });
  });
}

// Copy the sign-in email into another card's email field so the user does not
// retype it. A blank sign-in field leaves the target alone.
function carryEmail(root, targetSelector) {
  const email = root.querySelector("#sign-in-email").value.trim();
  if (email) {
    root.querySelector(targetSelector).value = email;
  }
}

// Basic format check: one @, no spaces, and a domain ending in a dot plus a
// letters-only TLD (or a punycode "xn--" one). Returns an error message, or ""
// when the address looks valid. It cannot prove a mailbox exists.
const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.(?:[A-Za-z]{2,}|xn--[A-Za-z0-9-]+)$/;

function emailError(email) {
  if (!email) {
    return "Email is required";
  }
  return EMAIL_PATTERN.test(email) ? "" : "Enter a valid email address";
}

export function unmount(root) {
  root.replaceChildren();
  _pendingEmail = null;
  _mfaSession = null;
  _otpSession = null;
  _otpAttempts = 0;
}

function isPresentationModeChecked() {
  return (
    _config?.showPresentationMode &&
    _root?.querySelector("#presentation-mode-checkbox")?.checked
  );
}

async function handleGoogleSignIn() {
  const { cognitoDomain, cognitoClientId, redirectUri } = _config;

  const verifier = generateCodeVerifier();
  const challenge = await generateCodeChallenge(verifier);
  const state = crypto.randomUUID();

  sessionStorage.setItem("oauth_code_verifier", verifier);
  sessionStorage.setItem("oauth_state", state);
  if (isPresentationModeChecked()) {
    sessionStorage.setItem(PRESENTATION_MODE_KEY, "true");
  }

  const url =
    `https://${cognitoDomain}.auth.${COGNITO_REGION}.amazoncognito.com/oauth2/authorize?` +
    new URLSearchParams({
      identity_provider: "Google",
      response_type: "code",
      client_id: cognitoClientId,
      redirect_uri: redirectUri,
      scope: "openid email profile",
      code_challenge: challenge,
      code_challenge_method: "S256",
      state,
    });
  window.location.href = url;
}

function generateCodeVerifier() {
  const array = new Uint8Array(32);
  crypto.getRandomValues(array);
  return btoa(String.fromCharCode(...array))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

async function generateCodeChallenge(verifier) {
  const encoded = new TextEncoder().encode(verifier);
  const hash = await crypto.subtle.digest("SHA-256", encoded);
  return btoa(String.fromCharCode(...new Uint8Array(hash)))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

function reset() {
  if (!_root) {
    return;
  }
  _root.querySelector("#sign-in-card").classList.remove("hidden");
  [
    "#sign-up-card",
    "#confirm-card",
    "#mfa-card",
    "#mfa-setup-card",
    "#forgot-password-card",
    "#reset-password-card",
    "#otp-request-card",
    "#otp-verify-card",
  ].forEach((id) => _root.querySelector(id)?.classList.add("hidden"));
  [
    "sign-in-form",
    "sign-up-form",
    "confirm-form",
    "mfa-form",
    "mfa-setup-form",
    "forgot-password-form",
    "reset-password-form",
    "otp-request-form",
    "otp-verify-form",
  ].forEach((id) => _root.querySelector(`#${id}`)?.reset());
  [
    "sign-in-error",
    "sign-up-error",
    "confirm-error",
    "mfa-error",
    "mfa-setup-error",
    "forgot-password-error",
    "reset-password-error",
    "otp-request-error",
    "otp-verify-error",
  ].forEach((id) => _root.querySelector(`#${id}`)?.classList.add("hidden"));
  _pendingEmail = null;
  _mfaSession = null;
  _otpSession = null;
  _otpAttempts = 0;
}

function startBusy(button, busyLabel) {
  if (button.disabled) {
    return false;
  }
  button.dataset.label = button.textContent;
  button.textContent = busyLabel;
  button.disabled = true;
  return true;
}

function endBusy(button) {
  button.textContent = button.dataset.label ?? button.textContent;
  button.disabled = false;
}

async function handleSignIn(e) {
  e.preventDefault();
  const error = _root.querySelector("#sign-in-error");
  error.classList.add("hidden");

  const email = _root.querySelector("#sign-in-email").value.trim();
  const password = _root.querySelector("#sign-in-password").value;

  try {
    const result = await Auth.signIn(email, password);

    if (result.challenge === "SOFTWARE_TOKEN_MFA") {
      _pendingEmail = email;
      _mfaSession = result.session;
      showMfaCard();
      return;
    }
    if (result.challenge === "MFA_SETUP") {
      _pendingEmail = email;
      _mfaSession = result.session;
      await showMfaSetupCard(result.session);
      return;
    }

    if (isPresentationModeChecked()) {
      sessionStorage.setItem(PRESENTATION_MODE_KEY, "true");
    }
    Session.save({
      accessToken: result.accessToken,
      idToken: result.idToken,
      refreshToken: result.refreshToken,
      expiresIn: result.expiresIn,
      email,
    });
    if (_onLogin) {
      _onLogin();
    }
  } catch (err) {
    if (
      err.code === "NotAuthorizedException" ||
      err.code === "UserNotFoundException"
    ) {
      error.textContent = "Incorrect email or password";
    } else if (err.code === "UserNotConfirmedException") {
      error.textContent = "Please confirm your email first";
    } else if (err.code === "ResourceNotFoundException") {
      error.textContent =
        "Service not configured. Please contact an administrator.";
    } else {
      error.textContent = err.message;
    }
    error.classList.remove("hidden");
  }
}

async function handleSignUp(e) {
  e.preventDefault();
  const error = _root.querySelector("#sign-up-error");
  error.classList.add("hidden");

  const email = _root.querySelector("#sign-up-email").value.trim();
  const password = _root.querySelector("#sign-up-password").value;
  const confirmPassword = _root.querySelector(
    "#sign-up-password-confirm",
  ).value;

  if (password !== confirmPassword) {
    error.textContent = "Passwords do not match";
    error.classList.remove("hidden");
    return;
  }

  const button = _root.querySelector("#sign-up-form button[type='submit']");
  if (!startBusy(button, "Creating account...")) {
    return;
  }

  try {
    await Auth.signUp(email, password);
  } catch (err) {
    if (
      err.code !== "UsernameExistsException" &&
      err.code !== "UserLambdaValidationException"
    ) {
      error.textContent =
        err.code === "InvalidPasswordException"
          ? "Password must be at least 12 characters"
          : err.code === "ResourceNotFoundException"
            ? "Service not configured. Please contact an administrator."
            : err.message;
      error.classList.remove("hidden");
      endBusy(button);
      return;
    }
  }
  endBusy(button);

  _pendingEmail = email;
  _root.querySelector("#sign-up-card").classList.add("hidden");
  _root.querySelector("#confirm-card").classList.remove("hidden");
  _root.querySelector("#confirm-email-display").textContent = email;
}

async function handleConfirm(e) {
  e.preventDefault();
  const error = _root.querySelector("#confirm-error");
  error.classList.add("hidden");

  const code = _root.querySelector("#confirm-code").value.trim();
  const button = _root.querySelector("#confirm-form button[type='submit']");
  if (!startBusy(button, "Confirming...")) {
    return;
  }

  try {
    await Auth.confirmSignUp(_pendingEmail, code);
    const password = _root.querySelector("#sign-up-password").value;
    const result = await Auth.signIn(_pendingEmail, password);

    if (result.challenge === "MFA_SETUP") {
      _mfaSession = result.session;
      await showMfaSetupCard(result.session);
      return;
    }
    if (result.challenge === "SOFTWARE_TOKEN_MFA") {
      _mfaSession = result.session;
      showMfaCard();
      return;
    }

    if (isPresentationModeChecked()) {
      sessionStorage.setItem(PRESENTATION_MODE_KEY, "true");
    }
    Session.save({
      accessToken: result.accessToken,
      idToken: result.idToken,
      refreshToken: result.refreshToken,
      expiresIn: result.expiresIn,
      email: _pendingEmail,
    });
    if (_onLogin) {
      _onLogin();
    }
  } catch {
    error.textContent =
      "That code didn't work. Please check your email and try again.";
    error.classList.remove("hidden");
  } finally {
    endBusy(button);
  }
}

function showMfaCard() {
  [
    "#sign-in-card",
    "#sign-up-card",
    "#confirm-card",
    "#mfa-setup-card",
  ].forEach((id) => _root.querySelector(id)?.classList.add("hidden"));
  _root.querySelector("#mfa-card").classList.remove("hidden");
}

async function showMfaSetupCard(session) {
  ["#sign-in-card", "#sign-up-card", "#confirm-card", "#mfa-card"].forEach(
    (id) => _root.querySelector(id)?.classList.add("hidden"),
  );
  _root.querySelector("#mfa-setup-card").classList.remove("hidden");

  try {
    const resp = await Auth.associateSoftwareToken(session);
    _mfaSession = resp.Session;
    const secret = resp.SecretCode;
    const otpUri = `otpauth://totp/DocumentAI:${_pendingEmail}?secret=${secret}&issuer=DocumentAI`;
    _root.querySelector("#mfa-secret-code").textContent = secret;
    await _config.QRCode.toCanvas(
      _root.querySelector("#mfa-qr-canvas"),
      otpUri,
      {
        width: 200,
        margin: 2,
      },
    );
  } catch (err) {
    const error = _root.querySelector("#mfa-setup-error");
    error.textContent = err.message;
    error.classList.remove("hidden");
  }
}

async function handleMfaVerify(e) {
  e.preventDefault();
  const error = _root.querySelector("#mfa-error");
  error.classList.add("hidden");

  const code = _root.querySelector("#mfa-code").value.trim();

  try {
    const tokens = await Auth.respondToMfaChallenge(
      _mfaSession,
      code,
      _pendingEmail,
    );
    if (isPresentationModeChecked()) {
      sessionStorage.setItem(PRESENTATION_MODE_KEY, "true");
    }
    Session.save({ ...tokens, email: _pendingEmail });
    if (_onLogin) {
      _onLogin();
    }
  } catch (err) {
    if (err.code === "NotAuthorizedException") {
      error.textContent = "Session expired. Please sign in again.";
      error.classList.remove("hidden");
      setTimeout(() => reset(), 2000);
      return;
    }
    error.textContent =
      err.code === "CodeMismatchException"
        ? "Invalid code. Please try again."
        : err.message;
    error.classList.remove("hidden");
  }
}

async function handleMfaSetupVerify(e) {
  e.preventDefault();
  const error = _root.querySelector("#mfa-setup-error");
  error.classList.add("hidden");

  const code = _root.querySelector("#mfa-setup-code").value.trim();

  try {
    const tokens = await Auth.verifySoftwareToken(
      _mfaSession,
      code,
      _pendingEmail,
    );
    if (isPresentationModeChecked()) {
      sessionStorage.setItem(PRESENTATION_MODE_KEY, "true");
    }
    Session.save({ ...tokens, email: _pendingEmail });
    if (_onLogin) {
      _onLogin();
    }
  } catch (err) {
    if (err.code === "NotAuthorizedException") {
      error.textContent = "Session expired. Please sign in again.";
      error.classList.remove("hidden");
      setTimeout(() => reset(), 2000);
      return;
    }
    error.textContent =
      err.code === "CodeMismatchException"
        ? "Invalid code. Please try again."
        : err.message;
    error.classList.remove("hidden");
  }
}

async function handleOtpRequest(e) {
  e.preventDefault();
  const error = _root.querySelector("#otp-request-error");
  error.classList.add("hidden");

  const email = _root.querySelector("#otp-email").value.trim();
  const invalid = emailError(email);
  if (invalid) {
    error.textContent = invalid;
    error.classList.remove("hidden");
    return;
  }
  const button = _root.querySelector("#otp-request-form button[type='submit']");
  if (!startBusy(button, "Sending...")) {
    return;
  }

  try {
    const result = await Auth.initiateOtpSignIn(email);
    _pendingEmail = email;
    _otpSession = result.session;
    _otpAttempts = 0;
    _root.querySelector("#otp-request-card").classList.add("hidden");
    _root.querySelector("#otp-verify-card").classList.remove("hidden");
    _root.querySelector("#otp-email-display").textContent = email;
  } catch (err) {
    error.textContent =
      err.code === "NotAuthorizedException" ||
      err.code === "UserNotConfirmedException"
        ? "Email codes aren't available for this account. Try signing in with Google or your password."
        : err.code === "LimitExceededException"
          ? "Too many attempts. Please try again later."
          : err.message;
    error.classList.remove("hidden");
  } finally {
    endBusy(button);
  }
}

async function handleOtpVerify(e) {
  e.preventDefault();
  const error = _root.querySelector("#otp-verify-error");
  error.classList.add("hidden");

  const code = _root.querySelector("#otp-code").value.trim();
  const button = _root.querySelector("#otp-verify-form button[type='submit']");
  if (!startBusy(button, "Verifying...")) {
    return;
  }

  try {
    const result = await Auth.respondToOtpChallenge(
      _otpSession,
      code,
      _pendingEmail,
    );
    if (result.challenge) {
      // Cognito issues a fresh challenge (same code) after a wrong answer
      _otpSession = result.session;
      _otpAttempts += 1;
      const left = Math.max(OTP_MAX_ATTEMPTS - _otpAttempts, 0);
      error.textContent = `Invalid code. ${left} ${left === 1 ? "attempt" : "attempts"} remaining.`;
      error.classList.remove("hidden");
      const codeInput = _root.querySelector("#otp-code");
      codeInput.value = "";
      codeInput.focus();
      return;
    }
    if (isPresentationModeChecked()) {
      sessionStorage.setItem(PRESENTATION_MODE_KEY, "true");
    }
    Session.save({ ...result, email: _pendingEmail });
    if (_onLogin) {
      _onLogin();
    }
  } catch (err) {
    if (err.code === "NotAuthorizedException") {
      error.textContent =
        "Code expired or incorrect. Please request a new one.";
      setTimeout(() => reset(), 2000);
    } else {
      error.textContent = err.message;
    }
    error.classList.remove("hidden");
  } finally {
    endBusy(button);
  }
}

async function handleForgotPassword(e) {
  e.preventDefault();
  const error = _root.querySelector("#forgot-password-error");
  error.classList.add("hidden");

  const email = _root.querySelector("#forgot-email").value.trim();
  const invalid = emailError(email);
  if (invalid) {
    error.textContent = invalid;
    error.classList.remove("hidden");
    return;
  }

  try {
    await Auth.forgotPassword(email);
    _pendingEmail = email;
    _root.querySelector("#forgot-password-card").classList.add("hidden");
    _root.querySelector("#reset-password-card").classList.remove("hidden");
  } catch (err) {
    if (err.code === "UserNotFoundException") {
      _pendingEmail = email;
      _root.querySelector("#forgot-password-card").classList.add("hidden");
      _root.querySelector("#reset-password-card").classList.remove("hidden");
    } else if (err.code === "LimitExceededException") {
      error.textContent = "Too many attempts. Please try again later.";
      error.classList.remove("hidden");
    } else {
      error.textContent = err.message;
      error.classList.remove("hidden");
    }
  }
}

async function handleResetPassword(e) {
  e.preventDefault();
  const error = _root.querySelector("#reset-password-error");
  error.classList.add("hidden");

  const code = _root.querySelector("#reset-code").value.trim();
  const newPassword = _root.querySelector("#reset-new-password").value;
  const confirmPassword = _root.querySelector("#reset-confirm-password").value;

  if (newPassword !== confirmPassword) {
    error.textContent = "Passwords do not match";
    error.classList.remove("hidden");
    return;
  }

  try {
    await Auth.confirmForgotPassword(_pendingEmail, code, newPassword);
    const result = await Auth.signIn(_pendingEmail, newPassword);

    if (result.challenge === "SOFTWARE_TOKEN_MFA") {
      _mfaSession = result.session;
      _root.querySelector("#reset-password-card").classList.add("hidden");
      showMfaCard();
      return;
    }

    Session.save({ ...result, email: _pendingEmail });
    if (_onLogin) {
      _onLogin();
    }
  } catch (err) {
    error.textContent =
      err.code === "CodeMismatchException" ||
      err.code === "ExpiredCodeException"
        ? "Invalid or expired code. Please request a new one."
        : err.code === "InvalidPasswordException"
          ? "Password must be at least 12 characters."
          : err.message;
    error.classList.remove("hidden");
  }
}
