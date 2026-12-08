const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("wmsDesktop", Object.freeze({
  printer: Object.freeze({
    getProfile: () => ipcRenderer.invoke("wms:printer:profile"),
    saveProfile: (profile) => ipcRenderer.invoke("wms:printer:save-profile", profile),
    preview: (jobs, profile) => ipcRenderer.invoke("wms:printer:preview", jobs, profile),
    checkStatus: () => ipcRenderer.invoke("wms:printer:check"),
    startService: () => ipcRenderer.invoke("wms:printer:start"),
    getHistory: () => ipcRenderer.invoke("wms:printer:history"),
    printLabels: (request) => ipcRenderer.invoke("wms:printer:print", request),
    cancelPrint: () => ipcRenderer.invoke("wms:printer:cancel"),
    onStatus: (callback) => {
      const listener = (_event, status) => callback(status);
      ipcRenderer.on("wms:printer:status", listener);
      return () => ipcRenderer.removeListener("wms:printer:status", listener);
    },
  }),
  getVersion: () => ipcRenderer.invoke("wms:get-version"),
  getApiBaseUrl: () => ipcRenderer.invoke("wms:get-api-base-url"),
  setApiBaseUrl: (apiBaseUrl) => ipcRenderer.invoke("wms:set-api-base-url", apiBaseUrl),
}));
