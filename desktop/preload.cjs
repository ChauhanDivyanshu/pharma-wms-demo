const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("wmsDesktop", Object.freeze({
  getVersion: () => ipcRenderer.invoke("wms:get-version"),
  getApiBaseUrl: () => ipcRenderer.invoke("wms:get-api-base-url"),
  setApiBaseUrl: (apiBaseUrl) => ipcRenderer.invoke("wms:set-api-base-url", apiBaseUrl),
}));
