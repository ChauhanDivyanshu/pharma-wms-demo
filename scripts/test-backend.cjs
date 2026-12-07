const { spawnSync } = require("node:child_process");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const python = path.join(root, "backend", ".venv", "Scripts", "python.exe");
const result = spawnSync(python, ["-m", "pytest", "tests", "-q"], {
  cwd: path.join(root, "backend"),
  stdio: "inherit",
  windowsHide: true,
});

if (result.error) {
  console.error(`Could not run backend tests: ${result.error.message}`);
  process.exit(1);
}
process.exit(result.status ?? 1);
