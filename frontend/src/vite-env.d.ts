/// <reference types="vite/client" />

interface WmsDesktopBridge {
  printer?: import("./services/printer").PrinterBridge;
  getVersion(): Promise<string>;
  getApiBaseUrl(): Promise<string>;
  setApiBaseUrl(apiBaseUrl: string): Promise<string>;
}

interface Window {
  wmsDesktop?: WmsDesktopBridge;
}
