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
  printerIntegration = registerPrinterIpc({ app, ipcMain, devServerUrl: DEV_SERVER_URL });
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
