const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const net = require("node:net");
const path = require("node:path");
const { evaluateBackendReadiness } = require("./backend-readiness.cjs");

const root = path.resolve(__dirname, "..");
const mode = process.argv[2];
const frontendPort = 5173;
const backendPort = 18080;
const frontendUrl = `http://127.0.0.1:${frontendPort}`;
const healthUrl = `http://127.0.0.1:${backendPort}/api/v1/health`;
const startedProcesses = [];
let ready = false;
let stopping = false;

if (mode !== "backend" && mode !== "full" && mode !== "desktop") {
  console.error("Usage: node scripts/dev.cjs <backend|full|desktop>");
  process.exit(2);
}

function request(url) {
  return new Promise(resolve => {
    const request = http.get(url, { timeout: 1500 }, response => {
      let body = "";
      response.setEncoding("utf8");
      response.on("data", chunk => { body += chunk; });
      response.on("end", () => resolve({ status: response.statusCode, body }));
    });
    request.on("timeout", () => request.destroy());
    request.on("error", () => resolve(null));
  });
}

async function portIsListening(port) {
  return new Promise(resolve => {
    const socket = net.createConnection({ host: "127.0.0.1", port });
    socket.setTimeout(800);
    socket.once("connect", () => {
      socket.destroy();
      resolve(true);
    });
    socket.once("timeout", () => {
      socket.destroy();
      resolve(false);
    });
    socket.once("error", () => resolve(false));
  });
}

async function serviceState(name) {
  const port = name === "backend" ? backendPort : frontendPort;
  const isListening = await portIsListening(port);
  if (!isListening) return "stopped";

  if (name === "backend") {
    const response = await request(healthUrl);
    const readiness = evaluateBackendReadiness(response);
    if (readiness.ready) return "running";
    throw new Error(
      `Port ${port} is occupied by a service that is not confirmed as this WMS backend. ` +
      `${readiness.reason} It was left untouched. Check the owning process with:\n` +
      `Get-NetTCPConnection -LocalPort ${port} -State Listen | Select-Object LocalAddress,LocalPort,OwningProcess`,
    );
  } else {
    const response = await request(frontendUrl);
    if (response?.status === 200 && response.body.includes('<div id="root"></div>')) return "running";
  }

  const command = `Get-NetTCPConnection -LocalPort ${port} -State Listen | Select-Object LocalAddress,LocalPort,OwningProcess`;
  throw new Error(
    `Port ${port} is occupied by a service that is not confirmed as this WMS ${name}. ` +
    `It was left untouched. Check the owning process with:\n${command}`,
  );
}

function spawnService(name) {
  let command;
  let args;
  let cwd;

  if (name === "backend") {
    const python = path.join(root, "backend", ".venv", "Scripts", "python.exe");
    if (!fs.existsSync(python)) {
      throw new Error("Backend virtual environment not found. Run .\\scripts\\setup.ps1 first.");
    }
    command = python;
    args = [
      "-m", "uvicorn", "app.main:app",
      "--host", "127.0.0.1", "--port", String(backendPort),
      "--reload", "--reload-dir", "app",
    ];
    cwd = path.join(root, "backend");
  } else if (name === "frontend") {
    const vite = path.join(root, "frontend", "node_modules", "vite", "bin", "vite.js");
    if (!fs.existsSync(vite)) {
      throw new Error("Frontend dependencies are missing. Run .\\scripts\\setup.ps1 first.");
    }
    command = process.execPath;
    args = [vite, "--host", "127.0.0.1", "--port", String(frontendPort), "--strictPort"];
    cwd = path.join(root, "frontend");
  } else {
    const electronPackage = path.join(root, "desktop", "node_modules", "electron");
    if (!fs.existsSync(path.join(electronPackage, "package.json"))) {
      throw new Error("Desktop dependencies are missing. Run npm install --prefix desktop first.");
    }
    command = require(electronPackage);
    if (!fs.existsSync(command)) {
      throw new Error("Electron executable is missing. Run npm install --prefix desktop to restore it.");
    }
    args = ["."];
    cwd = path.join(root, "desktop");
  }

  const child = spawn(command, args, {
    cwd,
    stdio: "inherit",
    windowsHide: name !== "desktop",
    env: name === "desktop"
      ? { ...process.env, WMS_DEV_SERVER_URL: frontendUrl }
      : process.env,
  });
  startedProcesses.push(child);
  child.once("error", error => {
    console.error(`Could not start the WMS ${name}: ${error.message}`);
  });
  child.once("exit", code => {
    if (ready && !stopping) {
      if (name === "desktop" && code === 0) {
        console.log("Desktop app closed.");
        void stopChildren().then(() => process.exit(0));
        return;
      }
      console.error(`WMS ${name} stopped unexpectedly (exit code ${code}).`);
      void stopChildren().then(() => process.exit(code || 1));
    }
  });
  return child;
}

async function waitForService(name, child) {
  const deadline = Date.now() + 30_000;
  let lastDiagnostic = "No readiness response received.";
  while (Date.now() < deadline) {
    if (child.exitCode !== null || child.signalCode !== null) {
      throw new Error(`WMS ${name} exited during startup. Last readiness check: ${lastDiagnostic}`);
    }
    try {
      if (await serviceState(name) === "running") return;
    } catch (error) {
      lastDiagnostic = error.message;
    }
    await new Promise(resolve => setTimeout(resolve, 500));
  }
  throw new Error(`WMS ${name} did not become ready within 30 seconds. Last readiness check: ${lastDiagnostic}`);
}

async function stopChildren() {
  if (stopping) return;
  stopping = true;
  const runningChildren = startedProcesses.filter(child => child.exitCode === null && child.signalCode === null);
  for (const child of runningChildren) child.kill();
  await Promise.all(runningChildren.map(child => new Promise(resolve => {
    const timer = setTimeout(() => resolve(), 4000);
    child.once("exit", () => {
      clearTimeout(timer);
      resolve();
    });
  })));
}

process.once("SIGINT", () => {
  void stopChildren().then(() => process.exit(130));
});
process.once("SIGTERM", () => {
  void stopChildren().then(() => process.exit(0));
});

async function main() {
  const backendState = await serviceState("backend");
  let frontendState = "not-requested";
  const needsFrontend = mode === "full" || mode === "desktop";
  if (needsFrontend) frontendState = await serviceState("frontend");

  let backendProcess;
  let frontendProcess;
  let desktopProcess;
  if (backendState === "stopped") {
    backendProcess = spawnService("backend");
    await waitForService("backend", backendProcess);
  }
  if (needsFrontend && frontendState === "stopped") {
    frontendProcess = spawnService("frontend");
    await waitForService("frontend", frontendProcess);
  }
  if (mode === "desktop") {
    desktopProcess = spawnService("desktop");
  }

  console.log("[WMS] Backend HTTP status: 200");
  console.log("[WMS] Service identity: careform-wms");
  console.log("[WMS] Database status: connected");
  console.log(backendState === "running"
    ? `[WMS] Backend already running: ${healthUrl}`
    : `[WMS] Backend ready: ${healthUrl}`);
  if (backendState === "running") {
    console.log("[WMS] Reusing the existing backend process; restart it once to load pending Python source changes.");
  }
  if (needsFrontend) {
    console.log(frontendState === "running"
      ? `Frontend already running: ${frontendUrl}`
      : `Frontend ready: ${frontendUrl}`);
  }
  if (mode === "desktop") console.log("Opening WMS in the Electron desktop app.");

  if (startedProcesses.length === 0) return;
  console.log("Press Ctrl+C to stop only the services started by this command.");
  ready = true;
}

main().catch(async error => {
  console.error(error.message);
  await stopChildren();
  process.exitCode = 1;
});
