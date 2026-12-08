import { ChangeEvent, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft, Download, FileUp, History, Plus, Search, Trash2, Truck,
} from "lucide-react";

import { Notice } from "../../components/common/Notice";
import { PageTitle } from "../../components/common/PageTitle";
import {
  api, type Contact, type Product, type SalesDocumentExtraction, type SalesDocumentUpload, type SalesOrder,
  type SalesOrderEvent, type SalesOrdersPage, type Warehouse,
} from "../../services/api";
import { errorMessage } from "../../utils/errorMessage";
import "../../styles/outbound.css";


type EntryMode = "MANUAL" | "PDF";
type DraftLine = {product_id: string; quantity: string; batch_constraint: string};
type ReviewLine = {
  serial: number;
  product_id: string;
  quantity: string;
  product_name: string;
  pack: string;
  batch_constraint: string;
  expiry: string;
};
type UploadedSource = {intake_id: number; filename: string};
type UploadBundle = SalesDocumentUpload & {
  supporting_intake_ids: number[];
  source_files: UploadedSource[];
};
type OrderFilters = {
  search: string;
  status: string;
  source: string;
  date_from: string;
  date_to: string;
};
type SalesSummary = {
  pending_picking: number;
  in_progress: number;
  ready_to_dispatch: number;
  dispatched_today: number;
  timezone: string;
};
type DispatchValidation = {
  eligible: boolean;
  order_id: number;
  order_version: number;
  errors: string[];
};

const newId = () => globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`;
const emptyDraftLine = (): DraftLine => ({product_id: "", quantity: "1", batch_constraint: ""});
const humanStatus = (status: string) => status === "DISPATCHED" ? "Dispatch to Party" : status.replaceAll("_", " ");
const positiveInteger = (value: string) => /^[1-9]\d*$/.test(value);

function combineUploadedDocuments(results: Array<{file: File; upload: SalesDocumentUpload}>): UploadBundle {
  if (!results.length) throw new Error("Select at least one delivery challan file.");
  const linkedOrderIds = [...new Set(results
    .map(item => item.upload.order_id)
    .filter((id): id is number => id !== null))];
  if (linkedOrderIds.length) {
    if (linkedOrderIds.length !== 1 || results.some(item => item.upload.order_id !== linkedOrderIds[0])) {
      throw new Error("These uploads are already linked to different orders. Open each order separately.");
    }
    return {
      ...results[0].upload,
      order_id: linkedOrderIds[0],
      supporting_intake_ids: [],
      source_files: [...new Map(results.map(item => [
        item.upload.intake_id,
        {intake_id: item.upload.intake_id, filename: item.file.name},
      ])).values()],
    };
  }

  const distinct = new Map<number, {file: File; upload: SalesDocumentUpload}>();
  for (const item of results) distinct.set(item.upload.intake_id, item);
  const sources = [...distinct.values()];
  const documentNumbers = [...new Set(sources
    .map(item => item.upload.extraction.document_number.trim().toLowerCase())
    .filter(Boolean))];
  if (documentNumbers.length > 1) {
    throw new Error("The selected files contain different challan numbers. Upload supporting pages for one challan together.");
  }

  const lines = new Map<string, SalesDocumentExtraction["lines"][number]>();
  for (const {upload} of sources) {
    for (const line of upload.extraction.lines) {
      const key = `${line.serial}|${(line.batch_constraint || "").trim().toLowerCase()}|${line.product_name.trim().toLowerCase()}`;
      const existing = lines.get(key);
      lines.set(key, existing ? {
        ...existing,
        product_code: existing.product_code || line.product_code,
        pack: existing.pack || line.pack,
        batch_constraint: existing.batch_constraint || line.batch_constraint,
        expiry: existing.expiry || line.expiry,
        quantity: existing.quantity ?? line.quantity,
        product_candidates: existing.product_candidates.length
          ? existing.product_candidates
          : line.product_candidates,
        suggested_product_id: existing.suggested_product_id ?? line.suggested_product_id,
        match_status: existing.match_status === "EXACT" ? existing.match_status : line.match_status,
      } : line);
    }
  }
  const extraction = sources[0].upload.extraction;
  const mergedExtraction: SalesDocumentExtraction = {
    ...extraction,
    document_number: sources.find(item => item.upload.extraction.document_number)?.upload.extraction.document_number
      || extraction.document_number,
    document_date: sources.find(item => item.upload.extraction.document_date)?.upload.extraction.document_date
      || extraction.document_date,
    party_name: sources.find(item => item.upload.extraction.party_name)?.upload.extraction.party_name
      || extraction.party_name,
    warnings: [...new Set(sources.flatMap(item => item.upload.extraction.warnings))]
      .filter(warning => !lines.size || !warning.startsWith("No complete product rows were recognized.")),
    lines: [...lines.values()].sort((left, right) => left.serial - right.serial),
    source_pages: sources.flatMap(item => item.upload.extraction.source_pages),
  };
  return {
    ...sources[0].upload,
    duplicate: sources.some(item => item.upload.duplicate),
    supporting_intake_ids: sources.slice(1).map(item => item.upload.intake_id),
    source_files: sources.map(item => ({intake_id: item.upload.intake_id, filename: item.file.name})),
    extraction: mergedExtraction,
  };
}

async function downloadFile(path: string, fallbackName: string): Promise<void> {
  const response = await api.get(path, {responseType: "blob"});
  const objectUrl = URL.createObjectURL(response.data);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = fallbackName;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(objectUrl);
}

function formatWarehouseTime(value: string | null | undefined, timezone: string): string {
  if (!value) return "—";
  return new Date(value).toLocaleString("en-IN", {timeZone: timezone, dateStyle: "medium", timeStyle: "short"});
}

export function Outbound() {
  const client = useQueryClient();
  const [mode, setMode] = useState<EntryMode>("MANUAL");
  const [selectedOrderId, setSelectedOrderId] = useState<number | null>(null);
  const [editingOrderId, setEditingOrderId] = useState<number | null>(null);
  const [documentNumber, setDocumentNumber] = useState("");
  const [documentDate, setDocumentDate] = useState("");
  const [customerId, setCustomerId] = useState("");
  const [warehouseId, setWarehouseId] = useState("");
  const [allocationStrategy, setAllocationStrategy] = useState<"FEFO" | "FIFO">("FEFO");
  const [reference, setReference] = useState("");
  const [remarks, setRemarks] = useState("");
  const [draftLines, setDraftLines] = useState<DraftLine[]>([emptyDraftLine()]);
  const [notice, setNotice] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [uploadedDocument, setUploadedDocument] = useState<UploadBundle | null>(null);
  const [reviewCustomerId, setReviewCustomerId] = useState("");
  const [reviewLines, setReviewLines] = useState<ReviewLine[]>([]);
  const [reviewDocumentNumber, setReviewDocumentNumber] = useState("");
  const [reviewDocumentDate, setReviewDocumentDate] = useState("");
  const [pickAmounts, setPickAmounts] = useState<Record<number, string>>({});
  const [pickReasons, setPickReasons] = useState<Record<number, string>>({});
  const [filters, setFilters] = useState<OrderFilters>({
    search: "", status: "", source: "", date_from: "", date_to: "",
  });
  const [page, setPage] = useState(1);

  const products = useQuery({
    queryKey: ["products"],
    queryFn: async () => (await api.get<Product[]>("/products")).data.filter(item => item.active),
  });
  const customers = useQuery({
    queryKey: ["customers"],
    queryFn: async () => (await api.get<Contact[]>("/customers")).data.filter(item => item.active),
  });
  const warehouses = useQuery({
    queryKey: ["warehouses"],
    queryFn: async () => (await api.get<Warehouse[]>("/warehouses")).data.filter(item => item.active),
  });
  const orderParams = {
    page,
    page_size: 20,
    search: filters.search || undefined,
    status: filters.status || undefined,
    source: filters.source || undefined,
    date_from: filters.date_from || undefined,
    date_to: filters.date_to || undefined,
  };
  const orders = useQuery({
    queryKey: ["sales-orders", orderParams],
    queryFn: async () => (await api.get<SalesOrdersPage>("/sales/orders", {params: orderParams})).data,
  });
  const summary = useQuery({
    queryKey: ["sales-summary"],
    queryFn: async () => (await api.get<SalesSummary>("/sales/summary")).data,
  });
  const detail = useQuery({
    queryKey: ["sales-order", selectedOrderId],
    enabled: selectedOrderId !== null,
    queryFn: async () => (await api.get<SalesOrder>(`/sales/orders/${selectedOrderId}`)).data,
  });
  const history = useQuery({
    queryKey: ["sales-order-events", selectedOrderId],
    enabled: selectedOrderId !== null,
    queryFn: async () => (await api.get<SalesOrderEvent[]>(`/sales/orders/${selectedOrderId}/events`)).data,
  });

  const invalidateSales = async (orderId?: number) => {
    await Promise.all([
      client.invalidateQueries({queryKey: ["sales-orders"]}),
      client.invalidateQueries({queryKey: ["sales-summary"]}),
      client.invalidateQueries({queryKey: ["sales-order", orderId]}),
      client.invalidateQueries({queryKey: ["sales-order-events", orderId]}),
      client.invalidateQueries({queryKey: ["dashboard"]}),
      client.invalidateQueries({queryKey: ["batches"]}),
      client.invalidateQueries({queryKey: ["storage"]}),
      client.invalidateQueries({queryKey: ["ledger"]}),
    ]);
  };

  const saveDraft = useMutation({
    mutationFn: async () => {
      if (!customerId) throw new Error("Select an active customer.");
      if (!draftLines.length || draftLines.some(line => !line.product_id || !positiveInteger(line.quantity))) {
        throw new Error("Choose a product and enter a positive whole quantity for every line.");
      }
      const payload = {
        client_operation_id: editingOrderId ? undefined : newId(),
        document_number: documentNumber.trim() || null,
        customer_id: Number(customerId),
        document_date: documentDate || null,
        warehouse_id: warehouseId ? Number(warehouseId) : null,
        allocation_strategy: allocationStrategy,
        reference: reference.trim(),
        remarks: remarks.trim(),
        lines: draftLines.map(line => ({
          product_id: Number(line.product_id),
          quantity: Number(line.quantity),
          batch_constraint: line.batch_constraint.trim() || null,
        })),
      };
      if (editingOrderId) {
        return (await api.put<SalesOrder>(`/sales/orders/${editingOrderId}`, payload)).data;
      }
      return (await api.post<SalesOrder>("/sales/orders", payload)).data;
    },
    onSuccess: async order => {
      setNotice(`Draft ${order.document_number} saved. No stock has been reserved.`);
      setEditingOrderId(null);
      setSelectedOrderId(order.id);
      await invalidateSales(order.id);
    },
    onError: error => setNotice(errorMessage(error)),
  });

  const upload = useMutation({
    mutationFn: async (selectedFiles: File[]) => {
      const results: Array<{file: File; upload: SalesDocumentUpload}> = [];
      for (const selectedFile of selectedFiles) {
        const body = new FormData();
        body.append("file", selectedFile);
        const response = await api.post<SalesDocumentUpload>("/sales/documents/extract", body);
        results.push({file: selectedFile, upload: response.data});
      }
      return combineUploadedDocuments(results);
    },
    onSuccess: result => {
      if (result.order_id) {
        setNotice("This uploaded challan already has a saved order; opening that record.");
        setSelectedOrderId(result.order_id);
        setUploadedDocument(null);
        return;
      }
      setUploadedDocument(result);
      setReviewDocumentNumber(result.extraction.document_number || "");
      setReviewDocumentDate(result.extraction.document_date || "");
      const matchingCustomer = customers.data?.find(
        customer => customer.name.trim().toLowerCase() === result.extraction.party_name.trim().toLowerCase(),
      );
      setReviewCustomerId(matchingCustomer ? String(matchingCustomer.id) : "");
      setReviewLines(result.extraction.lines.map(line => ({
        serial: line.serial,
        product_id: line.suggested_product_id ? String(line.suggested_product_id) : "",
        quantity: line.quantity === null ? "" : String(line.quantity),
        product_name: line.product_name,
        pack: line.pack || "",
        batch_constraint: line.batch_constraint || "",
        expiry: line.expiry || "",
      })));
      setNotice(result.duplicate
        ? "Existing upload records were loaded. Review the extracted line items before saving."
        : "Challan extracted for review only. No stock has been reserved.");
    },
    onError: error => setNotice(errorMessage(error)),
  });

  const review = useMutation({
    mutationFn: async () => {
      if (!uploadedDocument) throw new Error("Upload a challan before confirming review.");
      if (!reviewCustomerId) throw new Error("Select an active customer.");
      if (!reviewLines.length || reviewLines.some(line =>
        !line.product_id || !line.product_name.trim() || !positiveInteger(line.quantity),
      )) {
        throw new Error("Resolve every product and enter a positive whole quantity before saving.");
      }
      const body = {
        client_operation_id: newId(),
        supporting_intake_ids: uploadedDocument.supporting_intake_ids,
        document_number: reviewDocumentNumber.trim() || null,
        customer_id: Number(reviewCustomerId),
        document_date: reviewDocumentDate || null,
        lines: reviewLines.map(line => ({
          product_id: Number(line.product_id),
          quantity: Number(line.quantity),
          product_name_snapshot: line.product_name.trim(),
          pack_snapshot: line.pack.trim(),
          batch_constraint: line.batch_constraint.trim() || null,
        })),
      };
      return (await api.post<SalesOrder>(
        `/sales/documents/${uploadedDocument.intake_id}/review`,
        body,
      )).data;
    },
    onSuccess: async order => {
      setNotice(`Reviewed challan ${order.document_number} saved as a draft. No stock has been reserved.`);
      setSelectedOrderId(order.id);
      await invalidateSales(order.id);
    },
    onError: error => setNotice(errorMessage(error)),
  });

  const reserve = useMutation({
    mutationFn: async (order: SalesOrder) => (await api.post<SalesOrder>(
      `/sales/orders/${order.id}/reserve`,
      {client_operation_id: newId(), expected_order_version: order.version},
    )).data,
    onSuccess: async order => {
      setNotice(`Stock reserved for ${order.document_number}. On-hand inventory is unchanged.`);
      client.setQueryData(["sales-order", order.id], order);
      await invalidateSales(order.id);
    },
    onError: error => setNotice(errorMessage(error)),
  });

  const pick = useMutation({
    mutationFn: async (input: {
      order: SalesOrder;
      allocationId: number;
      cartonId: number | null;
      quantity: number;
      reason: string;
    }) => (await api.post<{event_id: number; order: SalesOrder}>(
      `/sales/orders/${input.order.id}/picks`,
      {
        reservation_id: input.allocationId,
        quantity: input.quantity,
        reason: input.reason,
        client_event_id: newId(),
        expected_order_version: input.order.version,
        carton_id: input.cartonId,
        source: "WEB",
      },
    )).data,
    onSuccess: async result => {
      setNotice("Pick saved on the server. Reserved stock and on-hand totals have not changed.");
      client.setQueryData(["sales-order", result.order.id], result.order);
      setPickAmounts({});
      setPickReasons({});
      await invalidateSales(result.order.id);
    },
    onError: error => setNotice(errorMessage(error)),
  });

  const undoPick = useMutation({
    mutationFn: async (input: {
      order: SalesOrder;
      pickEventId: number;
      quantity: number;
      reason: string;
    }) => (await api.post<{event_id: number; order: SalesOrder}>(
      `/sales/orders/${input.order.id}/picks/${input.pickEventId}/undo`,
      {
        client_event_id: newId(),
        expected_order_version: input.order.version,
        quantity: input.quantity,
        reason: input.reason,
      },
    )).data,
    onSuccess: async result => {
      setNotice("Pick correction saved as a compensating event; original history is preserved.");
      client.setQueryData(["sales-order", result.order.id], result.order);
      await invalidateSales(result.order.id);
    },
    onError: error => setNotice(errorMessage(error)),
  });

  const cancel = useMutation({
    mutationFn: async (input: {
      order: SalesOrder;
      reason: string;
      physicalReturnAcknowledged: boolean;
    }) => (await api.post<SalesOrder>(
      `/sales/orders/${input.order.id}/cancel`,
      {
        client_operation_id: newId(),
        expected_order_version: input.order.version,
        reason: input.reason,
        physical_return_acknowledged: input.physicalReturnAcknowledged,
      },
    )).data,
    onSuccess: async order => {
      setNotice(`Order ${order.document_number} cancelled. Its stock hold was released without changing on-hand.`);
      client.setQueryData(["sales-order", order.id], order);
      await invalidateSales(order.id);
    },
    onError: error => setNotice(errorMessage(error)),
  });

  const validate = useMutation({
    mutationFn: async (order: SalesOrder) => (await api.post<DispatchValidation>(
      `/sales/orders/${order.id}/validate`,
      null,
      {params: {expected_order_version: order.version}},
    )).data,
    onSuccess: result => {
      setNotice(result.eligible
        ? "Final server checks passed. Review the rows and confirm dispatch."
        : result.errors.join(" · "));
    },
    onError: error => setNotice(errorMessage(error)),
  });

  const dispatch = useMutation({
    mutationFn: async (order: SalesOrder) => (await api.post(
      `/sales/orders/${order.id}/dispatch`,
      {
        client_operation_id: newId(),
        expected_order_version: order.version,
        operator_confirmation: true,
      },
    )).data,
    onSuccess: async result => {
      setNotice(`${result.dispatch_number} completed: Dispatch to Party.`);
      await invalidateSales(Number(result.order_id));
    },
    onError: error => setNotice(errorMessage(error)),
  });

  const currentOrder = detail.data;
  const validationIsCurrent = validate.data?.eligible
    && currentOrder
    && validate.data.order_version === currentOrder.version;

  const updateDraftLine = (index: number, patch: Partial<DraftLine>) => {
    setDraftLines(previous => previous.map((line, position) => position === index ? {...line, ...patch} : line));
  };
  const updateReviewLine = (index: number, patch: Partial<ReviewLine>) => {
    setReviewLines(previous => previous.map((line, position) => position === index ? {...line, ...patch} : line));
  };

  const beginEditing = (order: SalesOrder) => {
    setEditingOrderId(order.id);
    setSelectedOrderId(null);
    setMode("MANUAL");
    setDocumentNumber(order.document_number === order.order_number ? "" : order.document_number);
    setDocumentDate(order.document_date || "");
    setCustomerId(order.customer_id ? String(order.customer_id) : "");
    setWarehouseId(order.warehouse_id ? String(order.warehouse_id) : "");
    setAllocationStrategy(order.allocation_strategy);
    setReference(order.reference);
    setRemarks(order.remarks);
    setDraftLines(order.lines.map(line => ({
      product_id: String(line.product_id),
      quantity: String(line.quantity),
      batch_constraint: line.batch_constraint || "",
    })));
  };

  const onFileSelected = (event: ChangeEvent<HTMLInputElement>) => {
    const selected = Array.from(event.target.files || []);
    setFiles(selected);
    setUploadedDocument(null);
    setReviewLines([]);
    if (selected.length > 2) {
      setFiles(selected.slice(0, 2));
      setNotice("Select up to two supporting files for one delivery challan.");
    } else {
      setNotice("");
    }
  };

  const handlePick = (order: SalesOrder, allocationId: number, cartonId: number | null, remaining: number) => {
    const amount = pickAmounts[allocationId] ?? String(remaining);
    const reason = pickReasons[allocationId] || "";
    if (!positiveInteger(amount) || Number(amount) > remaining) {
      setNotice(`Enter a whole quantity from 1 to ${remaining}.`);
      return;
    }
    if (Number(amount) < remaining && !reason.trim()) {
      setNotice("Add a reason when recording a short/partial pick.");
      return;
    }
    pick.mutate({
      order,
      allocationId,
      cartonId,
      quantity: Number(amount),
      reason: reason.trim(),
    });
  };

  const handleUndo = (order: SalesOrder, eventId: number, maxQuantity: number) => {
    const quantity = window.prompt(`Units to undo (1–${maxQuantity})`, String(maxQuantity));
    if (quantity === null) return;
    if (!positiveInteger(quantity) || Number(quantity) > maxQuantity) {
      setNotice(`Enter a whole quantity from 1 to ${maxQuantity}.`);
      return;
    }
    const reason = window.prompt("Correction reason");
    if (!reason?.trim()) {
      setNotice("A correction reason is required.");
      return;
    }
    undoPick.mutate({order, pickEventId: eventId, quantity: Number(quantity), reason: reason.trim()});
  };

  const handleCancel = (order: SalesOrder) => {
    const reason = window.prompt("Cancellation reason");
    if (!reason?.trim()) return;
    const hasPicks = order.picked_quantity > 0;
    const acknowledged = !hasPicks || window.confirm(
      "A physical return/unpick has been completed and acknowledged?",
    );
    if (!acknowledged) return;
    cancel.mutate({order, reason: reason.trim(), physicalReturnAcknowledged: hasPicks});
  };

  const handleDispatch = (order: SalesOrder) => {
    if (!validationIsCurrent) {
      setNotice("Run final server checks before dispatch.");
      return;
    }
    const confirmed = window.confirm(
      `Submit & Dispatch ${order.document_number} to ${order.customer_name}? This deducts stock exactly once.`,
    );
    if (confirmed) dispatch.mutate(order);
  };

  const saveRegister = async () => {
    try {
      await downloadFile(
        `/sales/orders/export.csv?${new URLSearchParams({
          ...(filters.search ? {search: filters.search} : {}),
          ...(filters.status ? {status: filters.status} : {}),
          ...(filters.source ? {source: filters.source} : {}),
        }).toString()}`,
        "sales-orders.csv",
      );
    } catch (error) {
      setNotice(errorMessage(error));
    }
  };

  if (selectedOrderId !== null) {
    return (
      <section className="content">
        <PageTitle eyebrow="OUTBOUND · PICKING & DISPATCH" title="Sales order detail" caption="Picks persist on the server; inventory changes only on final dispatch." />
        <button className="button light outbound-back" onClick={() => setSelectedOrderId(null)}><ArrowLeft size={15}/> Back to order register</button>
        {detail.isError && <Notice error="The sales order could not be loaded. Refresh and try again."/>}
        {detail.isLoading && <div className="empty">Loading order detail…</div>}
        {currentOrder && (
          <>
            <article className="card pad outbound-order-head">
              <div>
                <span className="eyebrow">{currentOrder.source_type === "OCR" ? "PDF / OCR" : "MANUAL"} · {currentOrder.allocation_strategy}</span>
                <h2>{currentOrder.document_number}</h2>
                <p>{currentOrder.customer_name} · {currentOrder.document_date || "Date not recorded"}</p>
                <small>Internal order {currentOrder.order_number} · v{currentOrder.version}</small>
              </div>
              <div className="outbound-order-actions">
                <span className={`pill status-${currentOrder.status.toLowerCase()}`}>{humanStatus(currentOrder.status)}</span>
                <button className="button light" onClick={() => downloadFile(
                  `/sales/orders/${currentOrder.id}/document.pdf`,
                  `${currentOrder.document_number}.pdf`,
                ).catch(error => setNotice(errorMessage(error)))}><Download size={15}/> Download DC PDF</button>
                {currentOrder.source_documents?.length
                  ? currentOrder.source_documents.map(source => (
                    <button className="button light" key={source.intake_id} onClick={() => downloadFile(
                      `/sales/documents/${source.intake_id}/file`,
                      source.filename,
                    ).catch(error => setNotice(errorMessage(error)))}><FileUp size={15}/> {source.filename}</button>
                  ))
                  : currentOrder.source_document_id !== null && <button className="button light" onClick={() => downloadFile(
                    `/sales/documents/${currentOrder.source_document_id}/file`,
                    `${currentOrder.document_number}-source.pdf`,
                  ).catch(error => setNotice(errorMessage(error)))}><FileUp size={15}/> Original upload</button>}
                {currentOrder.status === "DRAFT" && <button className="button secondary" onClick={() => beginEditing(currentOrder)}>Edit draft</button>}
                {!["DISPATCHED", "CANCELLED"].includes(currentOrder.status) && <button className="button light" onClick={() => handleCancel(currentOrder)}>Cancel order</button>}
              </div>
            </article>

            <div className="outbound-summary-grid">
              <div className="card pad outbound-summary"><small>Required</small><strong>{currentOrder.required_quantity}</strong></div>
              <div className="card pad outbound-summary"><small>Reserved</small><strong>{currentOrder.allocated_quantity}</strong></div>
              <div className="card pad outbound-summary"><small>Picked</small><strong>{currentOrder.picked_quantity}</strong></div>
              <div className="card pad outbound-summary"><small>Remaining</small><strong>{currentOrder.remaining_quantity}</strong></div>
            </div>

            {currentOrder.status === "DRAFT" && (
              <article className="card pad outbound-reserve">
                <div>
                  <h3>Review & reserve</h3>
                  <p>Review party, product lines and batch constraints. Drafts do not hold or deduct stock.</p>
                </div>
                <button className="button primary" disabled={reserve.isPending} onClick={() => {
                  if (window.confirm(`Confirm ${currentOrder.document_number} and reserve eligible ${currentOrder.allocation_strategy} stock?`)) {
                    reserve.mutate(currentOrder);
                  }
                }}>{reserve.isPending ? "Reserving…" : "Confirm & Reserve stock"}</button>
              </article>
            )}

            <article className="card pad">
              <div className="section-title"><span className="step">01</span><div><h2>Invoice line items</h2><p>Canonical quantities and batch requirements saved on this order.</p></div></div>
              <div className="outbound-lines">
                {currentOrder.lines.map(line => (
                  <div className="outbound-line" key={line.id}>
                    <div className="outbound-line-main">
                      <strong>{line.product}</strong>
                      <small>{line.product_code} · {line.pack || "unit"}{line.batch_constraint ? ` · required batch ${line.batch_constraint}` : ""}</small>
                    </div>
                    <div className="outbound-line-counts">
                      <span>Required <b>{line.quantity}</b></span>
                      <span>Allocated <b>{line.allocated_quantity}</b></span>
                      <span>Picked <b>{line.picked_quantity}</b></span>
                    </div>
                  </div>
                ))}
              </div>
            </article>

            {currentOrder.status !== "DRAFT" && currentOrder.status !== "CANCELLED" && currentOrder.status !== "DISPATCHED" && (
              <article className="card pad">
                <div className="section-title"><span className="step">02</span><div><h2>Pick allocations</h2><p>Pick each batch/location row explicitly. On-hand stock stays unchanged until dispatch.</p></div></div>
                <div className="outbound-table-wrap">
                  <table className="data-table outbound-pick-table">
                    <thead><tr>
                      <th>Serial / Product</th><th>Batch / Expiry</th><th>Pick source</th>
                      <th>Required</th><th>Picked</th><th>Remaining</th><th>Qty to pick</th><th>Action</th>
                    </tr></thead>
                    <tbody>
                      {currentOrder.lines.flatMap(line => line.allocations.map(allocation => {
                        const undoable = allocation.pick_events
                          .filter(event => event.action === "PICK")
                          .map(event => ({
                            event,
                            quantity: event.quantity_delta + allocation.pick_events
                              .filter(reversal => reversal.reverses_event_id === event.id)
                              .reduce((sum, reversal) => sum + reversal.quantity_delta, 0),
                          }))
                          .filter(item => item.quantity > 0);
                        return (
                          <tr key={allocation.reservation_id}>
                            <td><strong>{line.line_number}. {line.product}</strong><small>{line.product_code}</small></td>
                            <td>{allocation.batch}<small>Expiry {allocation.expiry_date} · {allocation.quality_status}</small></td>
                            <td>{allocation.location ? `${allocation.location.section || "—"} · ${allocation.location.code}` : "Location unavailable"}
                              <small>{allocation.carton_code ? `Carton ${allocation.carton_code}` : "Legacy / unmapped stock"}</small>
                            </td>
                            <td>{allocation.required_quantity}</td>
                            <td>{allocation.picked_quantity}<small>{allocation.status}</small></td>
                            <td>{allocation.remaining_quantity}</td>
                            <td>
                              <input className="outbound-qty" type="number" min="1" max={allocation.remaining_quantity}
                                value={pickAmounts[allocation.reservation_id] ?? String(allocation.remaining_quantity)}
                                disabled={!allocation.remaining_quantity || !["RESERVED", "PICKING"].includes(currentOrder.status)}
                                onChange={event => setPickAmounts(previous => ({...previous, [allocation.reservation_id]: event.target.value}))}/>
                              <input className="outbound-reason" type="text" maxLength={500} placeholder="Reason if short"
                                value={pickReasons[allocation.reservation_id] || ""}
                                disabled={!allocation.remaining_quantity || !["RESERVED", "PICKING"].includes(currentOrder.status)}
                                onChange={event => setPickReasons(previous => ({...previous, [allocation.reservation_id]: event.target.value}))}/>
                            </td>
                            <td>
                              <button className="button secondary" disabled={!allocation.remaining_quantity || pick.isPending}
                                onClick={() => handlePick(currentOrder, allocation.reservation_id, allocation.carton_id, allocation.remaining_quantity)}>
                                {pick.isPending && pick.variables?.allocationId === allocation.reservation_id ? "Saving…" : "Pick"}
                              </button>
                              {undoable.map(item => (
                                <button key={item.event.id} className="button light outbound-undo"
                                  disabled={undoPick.isPending || currentOrder.status === "DISPATCHED"}
                                  onClick={() => handleUndo(currentOrder, item.event.id, item.quantity)}>
                                  Undo {item.quantity}
                                </button>
                              ))}
                            </td>
                          </tr>
                        );
                      }))}
                    </tbody>
                  </table>
                </div>
                {currentOrder.lines.some(line => line.allocations.length === 0) && <div className="notice error">This order has no complete allocation. Reopen or cancel it; dispatch remains blocked.</div>}
              </article>
            )}

            {currentOrder.status === "PICKED" && (
              <article className="card pad outbound-dispatch">
                <div className="section-title"><span className="step">03</span><div><h2>Final dispatch review</h2><p>All required quantities must be picked and still eligible at the source.</p></div></div>
                <div className="outbound-dispatch-summary">
                  <strong>{currentOrder.document_number} · {currentOrder.customer_name}</strong>
                  {currentOrder.lines.flatMap(line => line.allocations.map(allocation => (
                    <small key={allocation.reservation_id}>{line.product} · {allocation.batch} · {allocation.location?.code || "Unmapped"} · {allocation.picked_quantity}/{allocation.required_quantity}</small>
                  )))}
                </div>
                {validate.data && !validate.data.eligible && <Notice error={validate.data.errors.join(" · ")}/>}
                <div className="outbound-order-actions">
                  <button className="button secondary" disabled={validate.isPending} onClick={() => validate.mutate(currentOrder)}>
                    {validate.isPending ? "Checking…" : "Run final server checks"}
                  </button>
                  <button className="button primary" disabled={!validationIsCurrent || dispatch.isPending}
                    onClick={() => handleDispatch(currentOrder)}>
                    <Truck size={15}/>{dispatch.isPending ? "Dispatching…" : "Submit & Dispatch to Party"}
                  </button>
                </div>
              </article>
            )}

            {currentOrder.status === "DISPATCHED" && currentOrder.dispatch && (
              <article className="card pad outbound-dispatch-complete">
                <span className="pill status-dispatched">Dispatch to Party</span>
                <h2>{currentOrder.dispatch.dispatch_number}</h2>
                <p>{currentOrder.customer_name} · {currentOrder.required_quantity} units · Dispatched by {currentOrder.dispatch.dispatched_by || "unknown"} · {formatWarehouseTime(currentOrder.dispatch.created_at, summary.data?.timezone || "Asia/Kolkata")}</p>
              </article>
            )}

            <article className="card pad">
              <div className="section-title"><span className="step"><History size={15}/></span><div><h2>Order activity</h2><p>UTC server timestamps; displayed in {summary.data?.timezone || "Asia/Kolkata"}.</p></div></div>
              {history.isError && <Notice error="Order activity could not be loaded."/>}
              {history.data?.length ? history.data.map(event => (
                <div className="outbound-event" key={event.id}>
                  <div><strong>{event.action.replaceAll("_", " ")}</strong><small>{event.actor || "unknown"} · {event.source}{event.device_id ? ` · ${event.device_id}` : ""}</small></div>
                  <div>{event.quantity_delta !== null ? `${event.quantity_delta > 0 ? "+" : ""}${event.quantity_delta}` : ""}<small>{formatWarehouseTime(event.created_at, summary.data?.timezone || "Asia/Kolkata")}</small></div>
                  {event.reason && <p>{event.reason}</p>}
                </div>
              )) : <div className="empty">{history.isLoading ? "Loading activity…" : "No business events recorded yet."}</div>}
            </article>
          </>
        )}
        {notice && <div className={notice.startsWith("Unable") || notice.startsWith("Request") || notice.includes("could not") ? "notice error" : "notice"}>{notice}</div>}
      </section>
    );
  }

  return (
    <section className="content">
      <PageTitle eyebrow="OUTBOUND · FEFO / FIFO" title="Sales orders & dispatch" caption="Create or review a delivery challan, reserve eligible stock, pick each allocation, then dispatch once."/>
      {notice && <div className={notice.startsWith("Unable") || notice.startsWith("Request") || notice.includes("could not") ? "notice error" : "notice"}>{notice}</div>}

      <div className="outbound-summary-grid">
        <div className="card pad outbound-summary"><small>Pending picking</small><strong>{summary.data?.pending_picking ?? "—"}</strong></div>
        <div className="card pad outbound-summary"><small>In progress</small><strong>{summary.data?.in_progress ?? "—"}</strong></div>
        <div className="card pad outbound-summary"><small>Ready to dispatch</small><strong>{summary.data?.ready_to_dispatch ?? "—"}</strong></div>
        <div className="card pad outbound-summary"><small>Dispatched today</small><strong>{summary.data?.dispatched_today ?? "—"}</strong><small>{summary.data?.timezone || "Asia/Kolkata"} business day</small></div>
      </div>
      {summary.isError && <Notice error="Sales summary could not be loaded."/>}

      <div className="outbound-entry-tabs" role="tablist" aria-label="Delivery challan entry method">
        <button className={mode === "MANUAL" ? "active" : ""} onClick={() => setMode("MANUAL")}>Manual challan</button>
        <button className={mode === "PDF" ? "active" : ""} onClick={() => setMode("PDF")}>Upload PDF / image</button>
      </div>

      {mode === "MANUAL" ? (
        <article className="card pad outbound-entry">
          <div className="section-title"><span className="step">01</span><div><h2>{editingOrderId ? "Edit sales order draft" : "Create delivery challan"}</h2><p>Save a draft first. Saving a draft does not reserve or deduct stock.</p></div></div>
          {customers.isError && <Notice error="Customer master could not be loaded; retry before creating a challan."/>}
          {products.isError && <Notice error="Product master could not be loaded; retry before creating a challan."/>}
          <div className="outbound-form-grid">
            <label>DC / challan number <span>Optional — generated when saved</span><input value={documentNumber} maxLength={60} onChange={event => setDocumentNumber(event.target.value)} placeholder="e.g. CF/2026/001"/></label>
            <label>Document date<input type="date" value={documentDate} onChange={event => setDocumentDate(event.target.value)}/></label>
            <label>Customer / party<select value={customerId} onChange={event => setCustomerId(event.target.value)}><option value="">Select active customer</option>{customers.data?.map(customer => <option key={customer.id} value={customer.id}>{customer.name} · {customer.code}</option>)}</select></label>
            <label>Source warehouse<select value={warehouseId} onChange={event => setWarehouseId(event.target.value)}><option value="">Any eligible warehouse</option>{warehouses.data?.map(warehouse => <option key={warehouse.id} value={warehouse.id}>{warehouse.name} · {warehouse.code}</option>)}</select></label>
            <label>Allocation strategy<select value={allocationStrategy} onChange={event => setAllocationStrategy(event.target.value as "FEFO" | "FIFO")}><option value="FEFO">FEFO · earliest expiry</option><option value="FIFO">FIFO · earliest receipt</option></select></label>
            <label>Reference<input value={reference} maxLength={120} onChange={event => setReference(event.target.value)} placeholder="Optional order reference"/></label>
            <label className="outbound-wide">Remarks<textarea rows={2} maxLength={2000} value={remarks} onChange={event => setRemarks(event.target.value)} placeholder="Optional dispatch instructions"/></label>
          </div>

          <div className="outbound-lines-heading"><div><h3>Product lines</h3><p>Required quantities are strict whole stock units. Pack size is descriptive; no conversion is assumed.</p></div><button className="button secondary" onClick={() => setDraftLines(lines => [...lines, emptyDraftLine()])}><Plus size={15}/> Add line</button></div>
          {draftLines.map((line, index) => {
            const product = products.data?.find(item => String(item.id) === line.product_id);
            return <div className="outbound-draft-row" key={`draft-${index}`}>
              <label>Product<select value={line.product_id} onChange={event => updateDraftLine(index, {product_id: event.target.value})}><option value="">Select active product</option>{products.data?.map(item => <option key={item.id} value={item.id}>{item.code} · {item.name}</option>)}</select></label>
              <label>Pack / stock unit<input value={product ? `${product.pack || "—"} · ${product.unit}` : ""} readOnly placeholder="From product master"/></label>
              <label>Required qty<input type="number" min="1" step="1" value={line.quantity} onChange={event => updateDraftLine(index, {quantity: event.target.value})}/></label>
              <label>Batch constraint (optional)<input maxLength={60} value={line.batch_constraint} onChange={event => updateDraftLine(index, {batch_constraint: event.target.value})} placeholder="Exact batch if DC specifies"/></label>
              <button className="button light outbound-remove" disabled={draftLines.length === 1} aria-label={`Remove product line ${index + 1}`} onClick={() => setDraftLines(lines => lines.filter((_, position) => position !== index))}><Trash2 size={15}/></button>
            </div>;
          })}
          <div className="outbound-form-footer">
            {editingOrderId && <button className="button light" onClick={() => {setEditingOrderId(null);setDraftLines([emptyDraftLine()]);}}>Stop editing</button>}
            <button className="button primary" disabled={saveDraft.isPending || customers.isLoading || products.isLoading} onClick={() => saveDraft.mutate()}>
              {saveDraft.isPending ? "Saving…" : editingOrderId ? "Save draft changes" : "Save draft"}
            </button>
          </div>
        </article>
      ) : (
        <article className="card pad outbound-entry">
          <div className="section-title"><span className="step">01</span><div><h2>Upload delivery challan</h2><p>Select the challan and packing slip together. Up to two searchable or scanned PDF / image files, 20 MB each.</p></div></div>
          <div className="outbound-upload-control">
            <input type="file" multiple accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg" onChange={onFileSelected}/>
            <button className="button primary" disabled={!files.length || upload.isPending} onClick={() => files.length > 0 && upload.mutate(files)}><FileUp size={15}/>{upload.isPending ? "Extracting…" : "Upload & extract"}</button>
          </div>
          {files.length > 0 && <div className="outbound-selected-files">{files.map(file => file.name).join(" · ")}</div>}
          {upload.isError && <Notice error={errorMessage(upload.error)}/>}
          {uploadedDocument && (
            <div className="outbound-review">
              <div className="outbound-review-head">
                <div><h3>Review extracted fields</h3><p>{uploadedDocument.extraction.document_number || "No DC number detected"} · {uploadedDocument.extraction.party_name || "Party not detected"} · {uploadedDocument.extraction.lines.length} items</p></div>
                <div className="outbound-source-downloads">{uploadedDocument.source_files.map(source => (
                  <button className="button light" key={source.intake_id} onClick={() => downloadFile(
                    `/sales/documents/${source.intake_id}/file`,
                    source.filename,
                  ).catch(error => setNotice(errorMessage(error)))}><Download size={15}/>{uploadedDocument.source_files.length > 1 ? `Open ${source.filename}` : "Open original"}</button>
                ))}</div>
              </div>
              {uploadedDocument.extraction.warnings.map(warning => <div className="notice" key={warning}>{warning}</div>)}
              {customers.isError && <Notice error="Customer master could not be loaded."/>}
              {products.isError && <Notice error="Product master could not be loaded."/>}
              <div className="outbound-form-grid">
                <label>DC / challan number<input value={reviewDocumentNumber} onChange={event => setReviewDocumentNumber(event.target.value)} maxLength={60}/></label>
                <label>Document date<input type="date" value={reviewDocumentDate} onChange={event => setReviewDocumentDate(event.target.value)}/></label>
                <label>Confirm active customer<select value={reviewCustomerId} onChange={event => setReviewCustomerId(event.target.value)}><option value="">Select customer master record</option>{customers.data?.map(customer => <option key={customer.id} value={customer.id}>{customer.name} · {customer.code}</option>)}</select></label>
              </div>
              <div className="outbound-review-table-wrap">
                <table className="data-table outbound-review-table">
                  <thead><tr><th>S.No.</th><th>Extracted product</th><th>Match active product</th><th>Pack</th><th>Batch</th><th>Expiry</th><th>Invoice qty</th><th>Action</th></tr></thead>
                  <tbody>{reviewLines.map((line, index) => (
                    <tr key={`review-${line.serial}-${index}`}>
                      <td>{line.serial}</td>
                      <td><input aria-label={`Product name on line ${line.serial}`} value={line.product_name} onChange={event => updateReviewLine(index, {product_name: event.target.value})}/></td>
                      <td><select aria-label={`Match product for line ${line.serial}`} value={line.product_id} onChange={event => updateReviewLine(index, {product_id: event.target.value})}><option value="">Select / resolve product</option>{products.data?.map(product => <option key={product.id} value={product.id}>{product.code} · {product.name}</option>)}</select></td>
                      <td><input aria-label={`Pack for line ${line.serial}`} value={line.pack} onChange={event => updateReviewLine(index, {pack: event.target.value})}/></td>
                      <td><input aria-label={`Batch for line ${line.serial}`} value={line.batch_constraint} onChange={event => updateReviewLine(index, {batch_constraint: event.target.value})}/></td>
                      <td>{line.expiry || "—"}</td>
                      <td><input aria-label={`Invoice quantity for line ${line.serial}`} type="number" min="1" step="1" value={line.quantity} onChange={event => updateReviewLine(index, {quantity: event.target.value})}/></td>
                      <td><button className="button light" aria-label={`Remove extracted line ${line.serial}`} onClick={() => setReviewLines(lines => lines.filter((_, position) => position !== index))}><Trash2 size={14}/> Remove</button></td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
              <p className="outbound-pick-guidance">After saving this order and reserving available stock, use Pick on each allocation in the order detail. Picks cannot be recorded before stock is reserved.</p>
              <div className="outbound-form-footer">
                <button className="button secondary" onClick={() => setReviewLines(lines => [...lines, {serial: lines.reduce((max, line) => Math.max(max, line.serial), 0) + 1, product_id: "", quantity: "", product_name: "", pack: "", batch_constraint: "", expiry: ""}])}><Plus size={15}/> Add line</button>
                <button className="button primary" disabled={review.isPending || !reviewLines.length} onClick={() => review.mutate()}>{review.isPending ? "Saving reviewed draft…" : "Confirm review & save draft"}</button>
              </div>
            </div>
          )}
        </article>
      )}
      {saveDraft.isError && <Notice error={errorMessage(saveDraft.error)}/>}
      {review.isError && <Notice error={errorMessage(review.error)}/>}

      <article className="card pad outbound-register">
        <div className="section-title"><span className="step">02</span><div><h2>Sales order register</h2><p>Drafts, reservations, picking progress and completed dispatches. Times use {summary.data?.timezone || "Asia/Kolkata"}.</p></div></div>
        <div className="outbound-register-filters">
          <label className="outbound-search"><Search size={16}/><input aria-label="Search order, customer, product or batch" placeholder="Search DC, party, product or batch" value={filters.search} onChange={event => {setPage(1);setFilters(previous => ({...previous, search: event.target.value}));}}/></label>
          <label>Status<select value={filters.status} onChange={event => {setPage(1);setFilters(previous => ({...previous, status: event.target.value}));}}><option value="">All statuses</option>{["DRAFT","RESERVED","PICKING","PICKED","DISPATCHED","CANCELLED"].map(status => <option key={status} value={status}>{humanStatus(status)}</option>)}</select></label>
          <label>Source<select value={filters.source} onChange={event => {setPage(1);setFilters(previous => ({...previous, source: event.target.value}));}}><option value="">All sources</option><option value="MANUAL">Manual</option><option value="OCR">OCR</option><option value="LEGACY">Legacy</option></select></label>
          <label>From<input type="date" value={filters.date_from} onChange={event => {setPage(1);setFilters(previous => ({...previous, date_from: event.target.value}));}}/></label>
          <label>To<input type="date" value={filters.date_to} onChange={event => {setPage(1);setFilters(previous => ({...previous, date_to: event.target.value}));}}/></label>
          <button className="button light" onClick={() => void saveRegister()}><Download size={15}/> Export CSV</button>
        </div>
        {orders.isError && <Notice error="Sales order register could not be loaded."/>}
        {orders.data?.items.length ? (
          <div className="outbound-order-list">
            {orders.data.items.map(order => (
              <div className="outbound-order-row" key={order.id}>
                <button className="outbound-order-open" onClick={() => setSelectedOrderId(order.id)}>
                  <span><strong>{order.document_number}</strong><small>Internal {order.order_number} · {order.customer_name} · {order.document_date || "No date"}</small></span>
                  <span><b>{order.line_count} lines · {order.required_quantity} required</b><small>{order.picked_quantity} picked · {order.remaining_quantity} remaining · {order.source_type}</small></span>
                  <span className={`pill status-${order.status.toLowerCase()}`}>{humanStatus(order.status)}</span>
                </button>
                <div className="outbound-list-actions">
                  <button className="button light" onClick={() => setSelectedOrderId(order.id)}>View / continue</button>
                  {order.status === "DRAFT" && <button className="button secondary" onClick={() => beginEditing(order)}>Edit draft</button>}
                </div>
              </div>
            ))}
          </div>
        ) : <div className="empty">{orders.isLoading ? "Loading orders…" : "No sales orders match these filters."}</div>}
        <div className="outbound-pagination">
          <span>{orders.data?.total ?? 0} records · page {page}</span>
          <div><button className="button light" disabled={page <= 1} onClick={() => setPage(current => current - 1)}>Previous</button><button className="button light" disabled={!orders.data || page * orders.data.page_size >= orders.data.total} onClick={() => setPage(current => current + 1)}>Next</button></div>
        </div>
      </article>
    </section>
  );
}
