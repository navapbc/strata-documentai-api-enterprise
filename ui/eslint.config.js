import { createRequire } from "module";
const require = createRequire(import.meta.url);
const noUnsanitized = require("./admin/node_modules/eslint-plugin-no-unsanitized");

const rules = {
  "no-unsanitized/method": "error",
  "no-unsanitized/property": "error",
  "no-unused-vars": ["error", {
    varsIgnorePattern: "^_",
    argsIgnorePattern: "^_",
    caughtErrorsIgnorePattern: "^_",
  }],
  "curly": "error",
};

const plugins = { "no-unsanitized": noUnsanitized };

export default [
  {
    files: ["admin/src/**/*.js", "admin/tests/**/*.js", "admin/e2e/**/*.js", "shared/**/*.js"],
    plugins,
    rules,
  },
];
