import { api } from "./api";
import type { PrintBatchResult, PrintLabelJob } from "./printer";

/** All identities come from persisted backend records. Never allocate an EPC during a reprint. */
export interface LabelRecord {
  id?: number | string;
  carton_id?: number;
  tag_id?: number;
  carton_code?: string;
  grn_id?: number;
  grn_number?: string;
  product?: string;
  product_name?: string;
  batch?: string;
  batch_number?: string;
  expiry_date?: string;
  actual_quantity?: number | null;
  quantity?: number | null;
  unit?: string;
  storage_section?: string | null;
  section?: string | null;
  epc?: string;
  qr_payload: string;
  label_version?: string;
}

export function labelToPrintJob(record: LabelRecord, identity: string): PrintLabelJob {
  if (!record.qr_payload || typeof record.qr_payload !== "string") {
    throw new Error("The backend did not return a persisted QR identity for this label.");
  }
  return {
    id: identity,
    qrData: record.qr_payload,
    labelVersion: record.label_version,
    epc: record.epc || undefined,
    productName: record.product_name || record.product || record.carton_code || "Carton",
    batchNumber: record.batch_number || record.batch,
    expiryDate: record.expiry_date,
    quantity: record.actual_quantity ?? record.quantity ?? undefined,
    unit: record.unit || "units",
    cartonCode: record.carton_code,
    grnNumber: record.grn_number || (record.grn_id ? `GRN-${String(record.grn_id).padStart(5, "0")}` : undefined),
    section: record.storage_section || record.section || undefined,
  };
}

export async function loadCartonLabel(cartonId: number): Promise<PrintLabelJob> {
  const { data } = await api.get<LabelRecord>(`/storage/cartons/${cartonId}/label`);
  return labelToPrintJob(data, `carton-${cartonId}`);
}

export async function loadTagLabel(tagId: number): Promise<PrintLabelJob> {
  const { data } = await api.get<LabelRecord>(`/rfid/tags/${tagId}/label`);
  return labelToPrintJob(data, `tag-${tagId}`);
}

function printEventPath(id: string): string {
  const match = /^(carton|tag)-(\d+)$/.exec(id);
  if (!match) throw new Error("This print job has no persisted warehouse record.");
  return match[1] === "carton" ? `/storage/cartons/${match[2]}/print-events` : `/rfid/tags/${match[2]}/print-events`;
}

export async function recordLabelPrintSubmission(request: {
  requestId: string;
  jobs: PrintLabelJob[];
  rfidEncodingRequested: boolean;
  reprintRequested: boolean;
}): Promise<void> {
  for (const job of request.jobs) {
    await api.post(printEventPath(job.id), {
      job_id: `${request.requestId}:${job.id}`,
      status: "SUBMITTED",
      expected_version: job.labelVersion,
      rfid_encoding_requested: request.rfidEncodingRequested,
      reprint_requested: request.reprintRequested,
      detail: "Operator authorized a roll-printer attempt. Device completion is not yet known.",
    });
  }
}

export async function recordLabelPrintResult(result: PrintBatchResult): Promise<void> {
  for (const item of result.results) {
    await api.post(printEventPath(item.id), {
      job_id: `${result.requestId}:${item.id}`,
      status: item.status === "confirmed" ? "DEVICE_CONFIRMED" : item.status === "unknown" ? "UNKNOWN" : "FAILED",
      detail: `${item.message} RFID encoding: ${item.rfidStatus}. This is client-reported device-service evidence.`,
    });
  }
}
