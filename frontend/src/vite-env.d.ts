/// <reference types="vite/client" />

interface WmsDesktopBridge {
  printer?: import("./services/printer").PrinterIpcBridge;
  getVersion(): Promise<string>;
  getApiBaseUrl(): Promise<string>;
  setApiBaseUrl(apiBaseUrl: string): Promise<string>;
}

interface Window {
  wmsDesktop?: WmsDesktopBridge;
}
