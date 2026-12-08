const { spawnSync } = require("node:child_process");
const { randomBytes } = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const python = process.env.WMS_TEST_PYTHON || path.join(root, "backend", ".venv", process.platform === "win32" ? "Scripts" : "bin", process.platform === "win32" ? "python.exe" : "python");
// app.main imports initialize the configured database before fixture overrides.
// Always isolate that bootstrap as well as fixture databases from warehouse data.
const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "careform-wms-tests-"));
let status = 1;
try {
  const result = spawnSync(python, ["-m", "pytest", "tests", "-q"], {
    cwd: path.join(root, "backend"),
    env: {
      ...process.env,
      DATABASE_URL: `sqlite:///${path.join(temporary, "bootstrap.db").replaceAll("\\", "/")}`,
      WMS_ENV: "test", APP_ENV: "test", ENVIRONMENT: "test", WMS_DEMO_MODE: "false",
      WMS_ADMIN_PASSWORD: randomBytes(24).toString("hex"),
      WMS_SECRET_KEY: randomBytes(32).toString("hex"),
      CORS_ORIGINS: "http://127.0.0.1:5173,wms://app",
    },
    stdio: "inherit",
    windowsHide: true,
  });
  if (result.error) console.error(`Could not run backend tests: ${result.error.message}`);
  status = result.status ?? 1;
} finally {
  fs.rmSync(temporary, { recursive: true, force: true });
}
process.exitCode = status;
