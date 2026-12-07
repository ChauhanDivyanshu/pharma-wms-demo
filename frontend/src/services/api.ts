import axios from "axios";

export const DEFAULT_API_BASE_URL = "http://127.0.0.1:18080/api/v1";
const environmentApiBase = import.meta.env.VITE_API_BASE_URL?.trim();
const isTemplateApiUrl = (value?: string) => Boolean(value?.toLowerCase().includes("your-wms-server-domain"));
const initialApiBase = environmentApiBase && !isTemplateApiUrl(environmentApiBase)
  ? environmentApiBase
  : DEFAULT_API_BASE_URL;

export const api = axios.create({
  baseURL: initialApiBase,
  timeout: 10_000,
});

let readOnlyPreview = false;

export function setApiPreviewMode(enabled: boolean): void {
  readOnlyPreview = enabled;
}

export function normalizeApiBaseUrl(value: string): string {
  let url: URL;
  try {
    url = new URL(value.trim());
  } catch {
    throw new Error("Enter a valid backend API URL.");
  }
  const loopback = ["localhost", "127.0.0.1", "::1", "[::1]"].includes(url.hostname);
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

export async function loadApiBaseUrl(): Promise<string> {
  const desktopUrl = await window.wmsDesktop?.getApiBaseUrl();
  const browserUrl = window.localStorage.getItem("wms_api_base_url");
  const savedUrl = [desktopUrl, browserUrl, environmentApiBase].find(value => value && !isTemplateApiUrl(value));
  const baseUrl = normalizeApiBaseUrl(savedUrl || DEFAULT_API_BASE_URL);
  api.defaults.baseURL = baseUrl;
  return baseUrl;
}

export async function saveApiBaseUrl(value: string): Promise<string> {
  const baseUrl = normalizeApiBaseUrl(value);
  if (window.wmsDesktop) {
    await window.wmsDesktop.setApiBaseUrl(baseUrl);
  } else {
    window.localStorage.setItem("wms_api_base_url", baseUrl);
  }
  api.defaults.baseURL = baseUrl;
  return baseUrl;
}

export async function testApiConnection(value: string): Promise<void> {
  const baseUrl = normalizeApiBaseUrl(value);
  const { data } = await axios.get(`${baseUrl}/health`, { timeout: 7_000 });
  if (data?.ok !== true) throw new Error("The backend health check did not return a healthy response.");
}

api.interceptors.request.use(config => {
  if (readOnlyPreview) throw new Error("Live backend data is disabled in read-only preview mode.");
  const token = sessionStorage.getItem("wms_access_token");
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

api.interceptors.response.use(response => response, async error => {
  const config = error.config as (typeof error.config & {_wmsRetried?: boolean}) | undefined;
  const refreshToken = sessionStorage.getItem("wms_refresh_token");
  if (error.response?.status !== 401 || !config || config._wmsRetried || !refreshToken || String(config.url).includes("/auth/")) {
    return Promise.reject(error);
  }
  config._wmsRetried = true;
  try {
    const refreshed = await axios.post(`${api.defaults.baseURL}/auth/refresh`, {refresh_token: refreshToken});
    sessionStorage.setItem("wms_access_token", refreshed.data.access_token);
    sessionStorage.setItem("wms_refresh_token", refreshed.data.refresh_token);
    config.headers.Authorization = `Bearer ${refreshed.data.access_token}`;
    return await api.request(config);
  } catch (refreshError) {
    sessionStorage.removeItem("wms_access_token");
    sessionStorage.removeItem("wms_refresh_token");
    sessionStorage.removeItem("wms_username");
    window.dispatchEvent(new Event("wms-session-expired"));
    return Promise.reject(refreshError);
  }
});

export interface DashboardSummary {
  products: number;
  warehouses: number;
  batches: number;
  physical_stock: number;
  pending_documents: number;
  generated_tags: number;
}

export interface Product {
  id: number;
  code: string;
  name: string;
  hsn: string;
  pack: string;
  manufacturer: string;
  category: string;
  subcategory: string;
  unit: string;
  purchase_price_paise: number;
  selling_price_paise: number;
  tax_rate_bps: number;
  minimum_stock: number;
  reorder_level: number;
  mrp_paise: number;
  storage_section: string | null;
  suggested_section: string | null;
  active: boolean;
  mrp: number;
}

export interface Warehouse {
  id: number;
  code: string;
  name: string;
  address: string;
  active: boolean;
}

export interface WarehouseLocation {
  id: number;
  warehouse_id: number;
  parent_id: number | null;
  code: string;
  name: string;
  level: string;
  storage_letter: string | null;
  warehouse?: string;
  path?: string[];
  active: boolean;
}

export interface Contact {
  id: number;
  code: string;
  name: string;
  gstin: string;
  phone: string;
  email: string;
  address: string;
  active: boolean;
}

export interface Batch {
  id: number;
  product_id: number;
  product: string;
  batch_number: string;
  manufacturing_date: string | null;
  expiry_date: string;
  quantity: number;
  location: string;
  quality_status: string;
}

export interface ExtractedLine {
  product_name: string;
  hsn: string;
  batch: string;
  quantity: number;
  pack: string;
  mrp_paise: number;
  manufacturing_date: string | null;
  expiry_date: string;
  manufacturer: string;
  confidence: number;
}

export interface ExtractedInvoice {
  document_id: number;
  invoice_number: string;
  invoice_date: string;
  party_name: string;
  grand_total_paise: number;
  expected_cartons: number | null;
  lines: ExtractedLine[];
  review_required: boolean;
  extracted_text: string;
}

export interface RfidTag {
  id: number;
  epc: string;
  product: string;
  batch: string;
  carton_code: string;
  status: string;
  simulation: boolean;
}

export interface SalesOrder {
  id: number;
  order_number: string;
  customer_name: string;
  allocation_strategy: "FEFO" | "FIFO";
  status: string;
  created_at: string;
  lines: {
    product_id: number;
    product: string;
    quantity: number;
    allocations: { batch: string; expiry_date: string; quantity: number; location: {id:number;code:string;name:string;section:string|null}|null }[];
  }[];
}

export interface GrnReceiving {
  id: number;
  invoice_number: string;
  invoice_date: string;
  party_name: string;
  total: number;
  status: string;
  expected_cartons: number;
  verified_cartons: number;
  cartons: {id:number;carton_code:string;status:string;mixed:boolean;location_id:number|null;verified_by:string;verified_at:string;items:{grn_line_id:number;product:string;batch:string;quantity:number}[]}[];
  lines: {
    id:number;
    line_number:number;
    product:string;
    batch:string;
    expiry_date:string;
    expected_quantity:number;
    verified_quantity:number|null;
    verified:boolean;
  }[];
}
