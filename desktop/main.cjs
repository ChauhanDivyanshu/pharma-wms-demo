const { app, BrowserWindow, dialog, ipcMain, Menu, net, protocol } = require("electron");
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { registerPrinterIpc } = require("./printer/index.cjs");
let printerIntegration;

const DEFAULT_API_BASE_URL = "http://127.0.0.1:18080/api/v1";
const DEV_SERVER_URL = process.env.WMS_DEV_SERVER_URL || "http://127.0.0.1:5173";

protocol.registerSchemesAsPrivileged([{
  scheme: "wms",
  privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true },
}]);

app.setName("Care Formulation Pharma WMS");

function normalizeApiBaseUrl(value) {
  let url;
  try {
    url = new URL(value);
  } catch {
    throw new Error("Enter a valid backend API URL.");
  }
  const loopback = ["localhost", "127.0.0.1", "::1"].includes(url.hostname);
  if (url.protocol !== "https:" && !(url.protocol === "http:" && loopback)) {
    throw new Error("Use HTTPS for the deployed backend. HTTP is allowed only for a local development server.");
  }
  if (url.username || url.password || url.search || url.hash) {
    throw new Error("The API URL cannot contain credentials, query parameters, or a fragment.");
  }
  let pathname = url.pathname.replace(/\/+$/, "");
  if (!pathname.toLowerCase().endsWith("/api/v1")) pathname += "/api/v1";
  return `${url.origin}${pathname}`;
}

function settingsPath() {
  return path.join(app.getPath("userData"), "settings.json");
}

function getApiBaseUrl() {
  const filePath = settingsPath();
  if (!fs.existsSync(filePath)) return DEFAULT_API_BASE_URL;
  const settings = JSON.parse(fs.readFileSync(filePath, "utf8"));
  return normalizeApiBaseUrl(settings.apiBaseUrl || DEFAULT_API_BASE_URL);
}

ipcMain.handle("wms:get-version", () => app.getVersion());
ipcMain.handle("wms:get-api-base-url", () => getApiBaseUrl());
ipcMain.handle("wms:set-api-base-url", (_event, value) => {
  const apiBaseUrl = normalizeApiBaseUrl(value);
  const filePath = settingsPath();
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, `${JSON.stringify({ apiBaseUrl }, null, 2)}\n`, { encoding: "utf8", mode: 0o600 });
  return apiBaseUrl;
});

async function backendPrinterRequest(accessToken, endpoint, payload) {
  if (typeof accessToken !== "string" || accessToken.length < 20 || accessToken.length > 4096) {
    throw new Error("Sign in again before using the printer.");
  }
  let response;
  try {
    response = await net.fetch(`${getApiBaseUrl()}${endpoint}`, {
      method: payload === undefined ? "GET" : "POST",
      headers: {
        Authorization: `Bearer ${accessToken}`,
        Accept: "application/json",
        ...(payload === undefined ? {} : { "Content-Type": "application/json" }),
      },
      ...(payload === undefined ? {} : { body: JSON.stringify(payload) }),
    });
  } catch {
    throw new Error("Could not verify printer authorization with the configured WMS backend.");
  }
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error("The WMS backend returned an invalid printer authorization response.");
  }
  if (!response.ok) {
    throw new Error(typeof data?.detail === "string" ? data.detail : `Printer authorization failed (HTTP ${response.status}).`);
  }
  return data;
}

function stableJson(value) {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(",")}]`;
  if (value && typeof value === "object") {
    const entries = Object.entries(value)
      .filter(([, item]) => item !== undefined)
      .sort(([left], [right]) => left.localeCompare(right));
    return `{${entries.map(([key, item]) => `${JSON.stringify(key)}:${stableJson(item)}`).join(",")}}`;
  }
  return JSON.stringify(value);
}

function backendLabelJob(label) {
  return {
    id: label.id,
    labelVersion: label.label_version,
    qrData: label.qr_payload,
    epc: label.epc || undefined,
    productName: label.product_name || label.product || label.carton_code || "Carton",
    batchNumber: label.batch_number || label.batch,
    expiryDate: label.expiry_date,
    quantity: label.actual_quantity ?? label.quantity ?? undefined,
    unit: label.unit || "units",
    cartonCode: label.carton_code,
    grnNumber: label.grn_number || (label.grn_id ? `GRN-${String(label.grn_id).padStart(5, "0")}` : undefined),
    section: label.storage_section || label.section || undefined,
  };
}

async function authorizePrinterRequest(accessToken, action, payload) {
  const user = await backendPrinterRequest(accessToken, "/auth/me");
  const permissions = new Set(Array.isArray(user.permissions) ? user.permissions : []);
  const requireAny = (allowed) => {
    if (!allowed.some((permission) => permissions.has(permission))) {
      throw new Error("Your current WMS permissions do not authorize this printer operation.");
    }
  };

  if (action === "configure") {
    requireAny(["printer.configure"]);
    return;
  }
  if (action === "read") {
    requireAny(["printer.read", "grn.print_qr", "rfid.print"]);
    return;
  }
  if (action === "cancel") {
    requireAny(["printer.configure", "grn.print_qr", "rfid.print"]);
    return;
  }
  if (action !== "print") {
    throw new Error("Unknown printer authorization operation.");
  }

  const request = payload;
  if (!request || !/^[a-zA-Z0-9-]{10,100}$/.test(request.requestId || "") || !Array.isArray(request.jobs)) {
    throw new Error("The printer request identity is invalid.");
  }
  for (const job of request.jobs) {
    const match = /^(carton|tag)-(\d+)$/.exec(job.id || "");
    if (!match || typeof job.labelVersion !== "string") {
      throw new Error("The label has no valid persisted identity or version.");
    }
    const labelPath = match[1] === "carton"
      ? `/storage/cartons/${match[2]}/label`
      : `/rfid/tags/${match[2]}/label`;
    const label = await backendPrinterRequest(accessToken, labelPath);
    if (stableJson(backendLabelJob(label)) !== stableJson(job)) {
      throw new Error("The label data differs from the current persisted WMS record. Reload the label before printing.");
    }
    const authorization = await backendPrinterRequest(accessToken, "/printer/authorize", {
      request_id: request.requestId,
      job,
      roll_type: request.profile.rollType,
      reprint_requested: request.reprint === true,
    });
    if (
      authorization.authorized !== true ||
      authorization.request_id !== request.requestId ||
      authorization.job_id !== job.id ||
      authorization.label_version !== job.labelVersion
    ) {
      throw new Error("The backend did not authorize this exact label version and print request.");
    }
  }
}

async function serveFrontend(request) {
  const requestedUrl = new URL(request.url);
  if (requestedUrl.host !== "app") return new Response("Not found", { status: 404 });

  let relativePath;
  try {
    relativePath = decodeURIComponent(requestedUrl.pathname).replace(/^\/+/, "");
  } catch {
    return new Response("Invalid path", { status: 400 });
  }
  const root = path.resolve(process.resourcesPath, "frontend");
  let filePath = path.resolve(root, relativePath || "index.html");
  if (filePath !== root && !filePath.startsWith(`${root}${path.sep}`)) {
    return new Response("Not found", { status: 404 });
  }
  if (!fs.existsSync(filePath) && path.extname(filePath) === "") filePath = path.join(root, "index.html");
  if (!fs.existsSync(filePath) || !fs.statSync(filePath).isFile()) {
    return new Response("Frontend asset not found", { status: 404 });
  }
  return net.fetch(pathToFileURL(filePath).toString());
}

function installApplicationMenu() {
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    {
      label: "Care Formulation WMS",
      submenu: [
        { label: "Reload application", accelerator: "Ctrl+R", click: () => BrowserWindow.getFocusedWindow()?.reload() },
        { type: "separator" },
        { role: "quit" },
      ],
    },
    {
      label: "Help",
      submenu: [{
        label: "About",
        click: () => dialog.showMessageBox(BrowserWindow.getFocusedWindow(), {
          type: "info",
          title: "About Care Formulation Pharma WMS",
          message: "Care Formulation Pharma WMS",
          detail: `Version ${app.getVersion()} · Frontend desktop client`,
        }),
      }],
    },
  ]));
}

async function createWindow() {
  const window = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 900,
    minHeight: 640,
    show: false,
    title: "Care Formulation Pharma WMS",
    icon: path.join(__dirname, "assets", "app.ico"),
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      preload: path.join(__dirname, "preload.cjs"),
    },
  });
  window.removeMenu();
  window.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  window.webContents.on("will-navigate", (event, url) => {
    const allowed = app.isPackaged
      ? url.startsWith("wms://app/")
      : new URL(url).origin === new URL(DEV_SERVER_URL).origin;
    if (!allowed) event.preventDefault();
  });
  window.webContents.once("did-fail-load", (_event, code, description, url, isMainFrame) => {
    if (isMainFrame && code !== -3) {
      dialog.showErrorBox(
        "WMS frontend could not load",
        `The desktop frontend failed to load.\n\n${description}\n${url}`,
      );
      app.quit();
    }
  });
  window.once("ready-to-show", () => window.show());

  if (app.isPackaged) {
    await window.loadURL("wms://app/index.html");
  } else {
    await window.loadURL(DEV_SERVER_URL);
  }
}

app.whenReady().then(async () => {
  protocol.handle("wms", serveFrontend);
  printerIntegration = registerPrinterIpc({
    app,
    ipcMain,
    devServerUrl: DEV_SERVER_URL,
    authorize: authorizePrinterRequest,
  });
  installApplicationMenu();
  try {
    await createWindow();
  } catch (error) {
    const detail = error instanceof Error ? error.message : "Unexpected frontend startup failure.";
    dialog.showErrorBox("WMS frontend could not load", detail);
    app.quit();
  }
});

app.on("window-all-closed", () => app.quit());

app.on("before-quit", () => printerIntegration?.shutdown());
