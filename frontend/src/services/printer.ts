export interface PrinterProfile {
  driver: "IDENTIUM_LEGACY_USB";
  widthMm: number;
  heightMm: number;
  gapMm: number;
  printAreaHeightMm: number;
  dpi: number;
  offsetXMm: number;
  offsetYMm: number;
  rollType: "RFID" | "PLAIN";
  template: "compact" | "full";
  darkness: number;
  speed: number;
}

export interface PrintLabelJob {
  id: string;
  labelVersion?: string;
  qrData: string;
  epc?: string;
  productName: string;
  batchNumber?: string;
  expiryDate?: string;
  quantity?: number;
  unit?: string;
  cartonCode?: string;
  grnNumber?: string;
  section?: string;
}

export interface PrintLabelResult {
  id: string;
  status: "confirmed" | "failed" | "unknown" | "not_sent";
  rfidStatus: "not_requested" | "unverified";
  message: string;
  vendorMessage?: string;
  completedAt?: string;
}

export interface PrintBatchResult {
  requestId: string;
  ok?: boolean;
  cancelled?: boolean;
  replay?: boolean;
  createdAt: string;
  reprint: boolean;
  results: PrintLabelResult[];
}

export interface PrinterStatus {
  serviceOnline: boolean;
  printerConnected: boolean | null;
  busy: boolean;
  message: string;
}

export interface PrintStatusEvent {
  requestId: string;
  id: string;
  status: "queued" | "submitted" | PrintLabelResult["status"];
  message?: string;
}

export interface LabelLayout {
  widthDots: number;
  heightDots: number;
  gapDots: number;
  qr: { x: number; y: number; size: number; moduleSize: number; modules: number };
  lines: Array<{ x: number; y: number; font: number; text: string }>;
  abbreviated: boolean;
  warnings?: string[];
}

export interface PrinterBridge {
  getProfile(): Promise<PrinterProfile>;
  saveProfile(profile: PrinterProfile): Promise<PrinterProfile>;
  preview(jobs: PrintLabelJob[], profile: PrinterProfile): Promise<LabelLayout[]>;
  checkStatus(): Promise<PrinterStatus>;
  startService(): Promise<{ ok: boolean; message: string }>;
  printLabels(request: { requestId: string; jobs: PrintLabelJob[]; profile: PrinterProfile; reprint: boolean }): Promise<PrintBatchResult>;
  cancelPrint(): Promise<{ ok: boolean; message: string }>;
  getHistory(): Promise<PrintBatchResult[]>;
  onStatus(callback: (event: PrintStatusEvent) => void): () => void;
}

export interface PrinterIpcBridge {
  getProfile(accessToken: string): Promise<PrinterProfile>;
  saveProfile(profile: PrinterProfile, accessToken: string): Promise<PrinterProfile>;
  preview(jobs: PrintLabelJob[], profile: PrinterProfile, accessToken: string): Promise<LabelLayout[]>;
  checkStatus(accessToken: string): Promise<PrinterStatus>;
  startService(accessToken: string): Promise<{ ok: boolean; message: string }>;
  printLabels(request: { requestId: string; jobs: PrintLabelJob[]; profile: PrinterProfile; reprint: boolean }, accessToken: string): Promise<PrintBatchResult>;
  cancelPrint(accessToken: string): Promise<{ ok: boolean; message: string }>;
  getHistory(accessToken: string): Promise<PrintBatchResult[]>;
  onStatus(callback: (event: PrintStatusEvent) => void): () => void;
}

export const DEFAULT_PRINTER_PROFILE: PrinterProfile = {
  driver: "IDENTIUM_LEGACY_USB", widthMm: 100, heightMm: 25, gapMm: 2,
  printAreaHeightMm: 25, dpi: 203, offsetXMm: 0, offsetYMm: 0,
  rollType: "RFID", template: "compact", darkness: 20, speed: 2,
};

export const LABEL_ROLL_PRESETS = [
  [100, 25], [100, 75], [73, 21], [50, 50], [80, 25], [80, 32], [30, 15],
  [38, 55], [50, 25], [45, 20], [45, 45], [50, 32],
] as const;

export const DESKTOP_PRINTER_MESSAGE = "Direct roll printing is available in CareForm WMS Desktop. This browser view can manage warehouse records, but cannot access the USB printer. Open the Electron app to print.";

let cachedIpcBridge: PrinterIpcBridge | undefined;
let cachedPrinterBridge: PrinterBridge | undefined;

function currentAccessToken(): string {
  const token = window.sessionStorage.getItem("wms_access_token");
  if (!token) throw new Error("Sign in again before using the printer.");
  return token;
}

export function getPrinter(): PrinterBridge | undefined {
  const ipc = window.wmsDesktop?.printer;
  if (!ipc) return undefined;
  if (ipc === cachedIpcBridge && cachedPrinterBridge) return cachedPrinterBridge;
  cachedIpcBridge = ipc;
  cachedPrinterBridge = {
    getProfile: () => ipc.getProfile(currentAccessToken()),
    saveProfile: (profile) => ipc.saveProfile(profile, currentAccessToken()),
    preview: (jobs, profile) => ipc.preview(jobs, profile, currentAccessToken()),
    checkStatus: () => ipc.checkStatus(currentAccessToken()),
    startService: () => ipc.startService(currentAccessToken()),
    printLabels: (request) => ipc.printLabels(request, currentAccessToken()),
    cancelPrint: () => ipc.cancelPrint(currentAccessToken()),
    getHistory: () => ipc.getHistory(currentAccessToken()),
    onStatus: (callback) => ipc.onStatus(callback),
  };
  return cachedPrinterBridge;
}

export function printerError(error: unknown): string {
  return error instanceof Error ? error.message : "The printer operation failed.";
}
