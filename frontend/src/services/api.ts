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
  if (
    data?.service !== "careform-wms" ||
    data?.ok !== true ||
    data?.status !== "healthy" ||
    data?.database !== "connected"
  ) {
    throw new Error("The backend health check did not return the healthy CareForm WMS response.");
  }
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
  available_stock?: number;
  stock_locations?: {id:number;name:string;code:string;path:string[];display_path?:string[];quantity:number}[];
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
  display_path?: string[];
  floor_code?: string;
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
  tag_type: string;
  quantity: number;
  location: string;
  location_code: string;
  status: string;
  simulation: boolean;
  source_carton_id?: number | null;
}

export interface SalesOrder {
  id: number;
  order_id: number;
  order_number: string;
  document_number: string;
  document_date: string | null;
  customer_id: number | null;
  customer_name: string;
  customer_address: string;
  source_type: string;
  source_document_id: number | null;
  source_documents?: {intake_id: number; filename: string}[];
  warehouse_id: number | null;
  allocation_strategy: "FEFO" | "FIFO";
  status: string;
  version: number;
  reference: string;
  remarks: string;
  billing_status: "PENDING" | "ISSUED";
  invoice_number: string | null;
  billed_by: string | null;
  billed_at: string | null;
  created_at: string;
  updated_at: string | null;
  last_activity: {action: string; actor: string; created_at: string} | null;
  line_count: number;
  required_quantity: number;
  allocated_quantity: number;
  picked_quantity: number;
  remaining_quantity: number;
  dispatch: {
    dispatch_number: string;
    status: string;
    dispatched_by: string | null;
    created_at: string;
  } | null;
  lines: {
    id: number;
    line_id: number;
    line_number: number;
    product_id: number;
    product_code: string;
    product: string;
    pack: string;
    batch_constraint: string | null;
    hsn: string;
    mrp_paise: number;
    rate_paise: number;
    discount_bps: number;
    cgst_bps: number;
    sgst_bps: number;
    quantity: number;
    required_quantity: number;
    allocated_quantity: number;
    shortage_quantity?: number;
    picked_quantity: number;
    remaining_quantity: number;
    allocations: {
      id: number;
      reservation_id: number;
      batch_id: number;
      batch: string;
      expiry_date: string;
      quality_status: string;
      location_id: number | null;
      location: {id:number;code:string;name:string;section:string|null}|null;
      carton_id: number | null;
      carton_code: string | null;
      carton_epc: string | null;
      quantity: number;
      required_quantity: number;
      reserved_quantity: number;
      picked_quantity: number;
      remaining_quantity: number;
      status: string;
      permitted_actions: string[];
      pick_events: {
        id: number;
        action: string;
        quantity_delta: number;
        reverses_event_id: number | null;
        actor: string;
        reason: string;
        created_at: string;
      }[];
    }[];
  }[];
}

export interface SalesOrdersPage {
  items: SalesOrder[];
  total: number;
  page: number;
  page_size: number;
}

export interface HandheldOrder {
  id: number;
  order_id: number;
  order_number: string;
  document_number: string;
  document_date: string | null;
  customer_name: string;
  status: string;
  version: number;
  line_count: number;
  required_quantity: number;
  allocated_quantity: number;
  picked_quantity: number;
  remaining_quantity: number;
  lines: {
    id: number;
    product: string;
    pack: string;
    batch_constraint: string | null;
    quantity: number;
    allocated_quantity: number;
    shortage_quantity: number;
    picked_quantity: number;
    allocations: {
      reservation_id: number;
      batch: string;
      expiry_date: string;
      location: {id:number;code:string;name:string;section:string|null}|null;
      carton_id: number | null;
      carton_epc: string | null;
      quantity: number;
      picked_quantity: number;
      remaining_quantity: number;
    }[];
  }[];
}
export interface HandheldOrdersPage {items: HandheldOrder[]; total: number; page: number; page_size: number}
export interface HandheldAuditItem {
  id: number;
  action: string;
  line_id: number | null;
  reservation_id: number | null;
  carton_id: number | null;
  quantity_delta: number;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
  actor: string | null;
  source: string;
  device_id: string | null;
  reason: string;
  operation_id: string;
  created_at: string;
}
export interface HandheldAuditLog {order_id: number; items: HandheldAuditItem[]; total: number}

export interface SalesDocumentExtraction {
  parser_version: string;
  document_format?: string;
  company_name?: string;
  document_number: string;
  document_date: string | null;
  party_name: string;
  cases?: number | null;
  warnings: string[];
  lines: {
    serial: number;
    product_name: string;
    product_code: string;
    pack: string;
    hsn?: string;
    manufacturer?: string;
    manufacturing_date?: string;
    batch_constraint: string | null;
    expiry: string;
    quantity: number | null;
    quantity_unit?: string;
    mrp?: string;
    rate?: string;
    discount?: string;
    cgst?: string;
    sgst?: string;
    gst_value?: string;
    value?: string;
    amount?: string;
    source_page: number;
    source_text: string;
    review_status: string;
    product_candidates: {id: number; code: string; name: string; pack: string}[];
    suggested_product_id: number | null;
    match_status: "EXACT" | "AMBIGUOUS" | "UNRESOLVED";
  }[];
  source_pages: {page: number; text: string}[];
}

export interface SalesDocumentUpload {
  intake_id: number;
  status: string;
  order_id: number | null;
  duplicate: boolean;
  extraction: SalesDocumentExtraction;
}

export interface SalesOrderEvent {
  id: number;
  action: string;
  order_line_id: number | null;
  reservation_id: number | null;
  pick_event_id: number | null;
  carton_id: number | null;
  quantity_delta: number | null;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
  actor: string | null;
  source: string;
  device_id: string | null;
  reason: string;
  operation_id: string;
  created_at: string;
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
  carton_mode?: "LINE" | "MANUAL";
  review_fields?: ExtractedInvoice;
  can_receive?: boolean;
  cartons: ReceivingCarton[];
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

export interface ReceivingHistoryEvent {
  id: number;
  carton_id: number | null;
  action: string;
  operator: string;
  created_at: string;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
}

export interface ReceivingCarton {
  id: number;
  carton_code: string;
  status: string;
  mixed: boolean;
  location_id: number | null;
  verified_by: string;
  verified_at: string | null;
  items: {grn_line_id:number;product:string;batch:string;quantity:number}[];
  grn_line_id?: number | null;
  product?: string;
  product_code?: string;
  batch?: string;
  expiry_date?: string;
  expected_quantity?: number;
  actual_quantity?: number | null;
  variance_quantity?: number;
  verification_status?: "PENDING" | "MATCHED" | "SHORTAGE" | "EXCESS" | "MISSING";
  physically_present?: boolean;
  verified?: boolean;
  printable?: boolean;
  epc?: string;
  label_print_status?: "SUBMITTED" | "DEVICE_CONFIRMED" | "FAILED" | "UNKNOWN" | null;
  label_print_detail?: string | null;
  label_print_updated_at?: string | null;
  qr_payload?: string;
  storage_section?: string | null;
  reason?: string;
}
