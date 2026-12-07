const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const net = require("node:net");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const mode = process.argv[2];
const frontendPort = 5173;
const backendPort = 18080;
const frontendUrl = `http://127.0.0.1:${frontendPort}`;
const healthUrl = `http://127.0.0.1:${backendPort}/api/v1/health`;
const startedProcesses = [];
let ready = false;
let stopping = false;

if (mode !== "backend" && mode !== "full") {
  console.error("Usage: node scripts/dev.cjs <backend|full>");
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
    if (response?.status === 200) {
      try {
        const health = JSON.parse(response.body);
        if (health.ok === true && health.database === "connected") return "running";
      } catch {
        // A non-WMS response on this port is handled as an occupied port below.
      }
    }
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
    args = ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(backendPort)];
    cwd = path.join(root, "backend");
  } else {
    const vite = path.join(root, "frontend", "node_modules", "vite", "bin", "vite.js");
    if (!fs.existsSync(vite)) {
      throw new Error("Frontend dependencies are missing. Run .\\scripts\\setup.ps1 first.");
    }
    command = process.execPath;
    args = [vite, "--host", "127.0.0.1", "--port", String(frontendPort), "--strictPort"];
    cwd = path.join(root, "frontend");
  }

  const child = spawn(command, args, { cwd, stdio: "inherit", windowsHide: true });
  startedProcesses.push(child);
  child.once("error", error => {
    console.error(`Could not start the WMS ${name}: ${error.message}`);
  });
  child.once("exit", code => {
    if (ready && !stopping) {
      console.error(`WMS ${name} stopped unexpectedly (exit code ${code}).`);
      void stopChildren().then(() => process.exit(code || 1));
    }
  });
  return child;
}

async function waitForService(name, child) {
  const deadline = Date.now() + 30_000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null || child.signalCode !== null) {
      throw new Error(`WMS ${name} exited during startup. Check the error output above.`);
    }
    try {
      if (await serviceState(name) === "running") return;
    } catch {
      // The service may have bound its port before its health route is ready.
    }
    await new Promise(resolve => setTimeout(resolve, 500));
  }
  throw new Error(`WMS ${name} did not become ready within 30 seconds.`);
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
  if (mode === "full") frontendState = await serviceState("frontend");

  let backendProcess;
  let frontendProcess;
  if (backendState === "stopped") {
    backendProcess = spawnService("backend");
    await waitForService("backend", backendProcess);
  }
  if (mode === "full" && frontendState === "stopped") {
    frontendProcess = spawnService("frontend");
    await waitForService("frontend", frontendProcess);
  }

  console.log(backendState === "running"
    ? `Backend already running: ${healthUrl}`
    : `Backend ready: ${healthUrl}`);
  if (mode === "full") {
    console.log(frontendState === "running"
      ? `Frontend already running: ${frontendUrl}`
      : `Frontend ready: ${frontendUrl}`);
  }

  if (startedProcesses.length === 0) return;
  console.log("Press Ctrl+C to stop only the services started by this command.");
  ready = true;
}

main().catch(async error => {
  console.error(error.message);
  await stopChildren();
  process.exitCode = 1;
});
