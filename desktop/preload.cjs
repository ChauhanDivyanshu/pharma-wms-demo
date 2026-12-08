const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("wmsDesktop", Object.freeze({
  printer: Object.freeze({
    getProfile: (accessToken) => ipcRenderer.invoke("wms:printer:profile", accessToken),
    saveProfile: (profile, accessToken) => ipcRenderer.invoke("wms:printer:save-profile", profile, accessToken),
    preview: (jobs, profile, accessToken) => ipcRenderer.invoke("wms:printer:preview", jobs, profile, accessToken),
    checkStatus: (accessToken) => ipcRenderer.invoke("wms:printer:check", accessToken),
    startService: (accessToken) => ipcRenderer.invoke("wms:printer:start", accessToken),
    getHistory: (accessToken) => ipcRenderer.invoke("wms:printer:history", accessToken),
    printLabels: (request, accessToken) => ipcRenderer.invoke("wms:printer:print", request, accessToken),
    cancelPrint: (accessToken) => ipcRenderer.invoke("wms:printer:cancel", accessToken),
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
