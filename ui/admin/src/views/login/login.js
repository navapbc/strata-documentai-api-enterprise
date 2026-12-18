import {
  mount as sharedMount,
  unmount as sharedUnmount,
  onLoginSuccess,
} from "../../../../shared/views/login/login.js";
import QRCode from "qrcode";

export { onLoginSuccess };

function buildMarketingPanel() {
  const div = document.createElement("div");
  div.className = "login-marketing";
  div.innerHTML = `
    <h2 class="marketing-tagline">Manage API access for your documents.</h2>
    <p class="marketing-intro">
      The DocumentAI Console gives admins a single place to issue keys, configure extraction
      rules, and audit usage.
    </p>
    <ul class="value-props">
      <li>
        <span class="value-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="currentColor">
            <path fill-rule="evenodd" d="M15.75 1.5a6.75 6.75 0 0 0-6.651 7.906c.067.39-.032.717-.221.906l-6.5 6.499a3 3 0 0 0-.878 2.121v2.818c0 .414.336.75.75.75H6a.75.75 0 0 0 .75-.75v-1.5h1.5A.75.75 0 0 0 9 19.5V18h1.5a.75.75 0 0 0 .53-.22l2.658-2.658c.19-.189.517-.288.906-.22A6.75 6.75 0 1 0 15.75 1.5Zm0 3a.75.75 0 0 0 0 1.5A2.25 2.25 0 0 1 18 8.25a.75.75 0 0 0 1.5 0 3.75 3.75 0 0 0-3.75-3.75Z" clip-rule="evenodd" />
          </svg>
        </span>
        <div><strong>Rotate API keys</strong> in seconds, with full revocation history.</div>
      </li>
      <li>
        <span class="value-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <line x1="4" y1="6" x2="20" y2="6" /><line x1="4" y1="12" x2="20" y2="12" /><line x1="4" y1="18" x2="20" y2="18" />
            <circle cx="9" cy="6" r="2" fill="#fff" /><circle cx="15" cy="12" r="2" fill="#fff" /><circle cx="7" cy="18" r="2" fill="#fff" />
          </svg>
        </span>
        <div><strong>Tune extraction rules</strong> per blueprint without redeploying.</div>
      </li>
      <li>
        <span class="value-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 2 4 5v6c0 5 3.5 9.5 8 11 4.5-1.5 8-6 8-11V5l-8-3z" /><polyline points="9 12 11 14 15 10" />
          </svg>
        </span>
        <div><strong>Audit every action</strong> taken against your tenant.</div>
      </li>
    </ul>
  `;
  return div;
}

export function mount(root, config = {}) {
  sharedMount(root, {
    ...config,
    appName: "DocumentAI Console",
    loginIntro: "Welcome back.",
    signUpIntro: "Get started with an account.",
    createAccountText: "New to DocumentAI?",
    showHideSensitiveData: true,
    QRCode,
    marketingPanel: buildMarketingPanel(),
  });
}

export function unmount(root) {
  sharedUnmount(root);
}
