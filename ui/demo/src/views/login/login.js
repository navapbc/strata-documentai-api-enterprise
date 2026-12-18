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
    <h2 class="marketing-tagline">Test document extraction without the setup.</h2>
    <p class="marketing-intro">
      Upload a document and see extracted fields with bounding box overlays - no API keys or
      configuration required.
    </p>
  `;
  return div;
}

export function mount(root, config = {}) {
  sharedMount(root, {
    ...config,
    appName: "DocumentAI Demo",
    loginIntro: "Sign in to upload and test document extraction.",
    signUpIntro: "Get started with a demo account.",
    createAccountText: "New here?",
    showHideSensitiveData: false,
    QRCode,
    marketingPanel: buildMarketingPanel(),
  });
}

export function unmount(root) {
  sharedUnmount(root);
}
