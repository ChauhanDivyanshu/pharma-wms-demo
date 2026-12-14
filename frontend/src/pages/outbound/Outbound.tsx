import { ChangeEvent, useState } from "react";
import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft, Download, FileUp, History, Search, Truck,
} from "lucide-react";

import { Notice } from "../../components/common/Notice";
import { PageTitle } from "../../components/common/PageTitle";
import {
  api, type SalesDocumentExtraction, type SalesDocumentUpload, type SalesOrder,
  type SalesOrderEvent, type SalesOrdersPage,
} from "../../services/api";
import { errorMessage } from "../../utils/errorMessage";
import "../../styles/outbound.css";


type ReviewLine = {
  serial: number;
  product_id: string;
  quantity: string;
  hsn: string;
  mrp: string;
  rate: string;
  discount: string;
  cgst: string;
  sgst: string;
  product_name: string;
  pack: string;
  batch_constraint: string;
  expiry: string;
  manufacturer: string;
  manufacturing_date: string;
  product_candidates: SalesDocumentExtraction["lines"][number]["product_candidates"];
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
const humanStatus = (status: string) => status === "DISPATCHED" ? "Dispatch to Party" : status.replaceAll("_", " ");
const positiveInteger = (value: string) => /^[1-9]\d*$/.test(value);
const moneyPaise = (value: string) => Math.max(0, Math.round((Number(value.replace(/,/g, "")) || 0) * 100));
const percentBps = (value: string) => Math.min(10000, Math.max(0, Math.round((Number(value.replace("%", "")) || 0) * 100)));
const reviewLineKey = (line: ReviewLine) => `${line.serial}|${line.batch_constraint}|${line.product_name}`;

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
      const key = `${line.serial}|${(line.batch_constraint || "").trim().toLowerCase()}`;
      const existing = lines.get(key);
      if (!existing) {
        lines.set(key, line);
        continue;
      }
      const candidates = [...new Map([
        ...(existing.product_candidates || []),
        ...(line.product_candidates || []),
      ].map(product => [product.id, product])).values()];
      const suggestedIds = [...new Set(
        [existing.suggested_product_id, line.suggested_product_id]
          .filter((id): id is number => id !== null),
      )];
      lines.set(key, {
        ...existing,
        product_name: line.product_name.length > existing.product_name.length
          ? line.product_name
          : existing.product_name,
        product_code: existing.product_code || line.product_code,
        pack: existing.pack || line.pack,
        manufacturer: existing.manufacturer || line.manufacturer,
        manufacturing_date: existing.manufacturing_date || line.manufacturing_date,
        hsn: existing.hsn || line.hsn,
        batch_constraint: existing.batch_constraint || line.batch_constraint,
        expiry: existing.expiry || line.expiry,
        quantity: existing.quantity ?? line.quantity,
        quantity_unit: existing.quantity_unit || line.quantity_unit,
        mrp: existing.mrp || line.mrp,
        rate: existing.rate || line.rate,
        discount: existing.discount || line.discount,
        cgst: existing.cgst || line.cgst,
        sgst: existing.sgst || line.sgst,
        gst_value: existing.gst_value || line.gst_value,
        value: existing.value || line.value,
        amount: existing.amount || line.amount,
        product_candidates: candidates,
        suggested_product_id: candidates.length === 1 && suggestedIds.length === 1 ? suggestedIds[0] : null,
        match_status: candidates.length === 1 && suggestedIds.length === 1
          ? "EXACT"
          : candidates.length > 1
            ? "AMBIGUOUS"
            : "UNRESOLVED",
      });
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
  const [selectedOrderId, setSelectedOrderId] = useState<number | null>(null);
  const [notice, setNotice] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [uploadedDocument, setUploadedDocument] = useState<UploadBundle | null>(null);
  const [reviewLines, setReviewLines] = useState<ReviewLine[]>([]);
  const [productSearch, setProductSearch] = useState<Record<string, string>>({});
  const [pickAmounts, setPickAmounts] = useState<Record<number, string>>({});
  const [pickReasons, setPickReasons] = useState<Record<number, string>>({});
  const [cancelTarget, setCancelTarget] = useState<SalesOrder | null>(null);
  const [cancelReason, setCancelReason] = useState("");
  const [cancelReturnAcknowledged, setCancelReturnAcknowledged] = useState(false);
  const [filters, setFilters] = useState<OrderFilters>({
    search: "", status: "", source: "", date_from: "", date_to: "",
  });
  const [page, setPage] = useState(1);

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
  const unresolvedLines = reviewLines.filter(line => !line.product_id);
  const productMatchQueries = useQueries({
    queries: unresolvedLines.map(line => {
      const query = productSearch[reviewLineKey(line)] ?? line.product_name;
      return {
        queryKey: ["sales-product-matches", reviewLineKey(line), query],
        enabled: Boolean(uploadedDocument && query.trim().length >= 2),
        queryFn: async () => (await api.get<Array<{id: number; code: string; name: string; pack: string}>>(
          "/sales/product-matches",
          {params: {query}},
        )).data,
      };
    }),
  });
  const productMatchesByLine = new Map(unresolvedLines.map((line, index) => [
    reviewLineKey(line),
    productMatchQueries[index]?.data || [],
  ]));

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
      setProductSearch({});
      setReviewLines(result.extraction.lines.map(line => ({
        serial: line.serial,
        product_id: line.suggested_product_id ? String(line.suggested_product_id) : "",
        quantity: line.quantity === null ? "" : String(line.quantity),
        hsn: line.hsn || "",
        mrp: line.mrp || "",
        rate: line.rate || "",
        discount: line.discount || "",
        cgst: line.cgst || "",
        sgst: line.sgst || "",
        product_name: line.product_name,
        pack: line.pack || "",
        batch_constraint: line.batch_constraint || "",
        expiry: line.expiry || "",
        manufacturer: line.manufacturer || "",
        manufacturing_date: line.manufacturing_date || "",
        product_candidates: line.product_candidates || [],
      })));
      const unmatched = result.extraction.lines.filter(line => line.match_status !== "EXACT").length;
      setNotice(result.duplicate
        ? "This file was uploaded before. The saved extraction is ready to continue."
        : unmatched
          ? `${result.extraction.lines.length} line(s) extracted. Resolve the highlighted product matches before creating the order.`
          : `${result.extraction.lines.length} line(s) matched. Review the read-only rows and create the order to reserve stock.`);
    },
    onError: error => setNotice(errorMessage(error)),
  });

  const review = useMutation({
    mutationFn: async () => {
      if (!uploadedDocument) throw new Error("Upload a challan before confirming review.");
      if (!reviewLines.length || reviewLines.some(line =>
        !line.product_id || !line.product_name.trim() || !positiveInteger(line.quantity),
      )) {
        throw new Error("Resolve every product and confirm each extracted quantity before continuing.");
      }
      const body = {
        client_operation_id: newId(),
        supporting_intake_ids: uploadedDocument.supporting_intake_ids,
        document_number: uploadedDocument.extraction.document_number || null,
        party_name: uploadedDocument.extraction.party_name || null,
        document_date: uploadedDocument.extraction.document_date || null,
        lines: reviewLines.map(line => ({
          product_id: Number(line.product_id),
          quantity: Number(line.quantity),
          product_name_snapshot: line.product_name.trim(),
          pack_snapshot: line.pack.trim(),
          batch_constraint: line.batch_constraint.trim() || null,
          hsn_snapshot: line.hsn.trim(),
          mrp_paise: moneyPaise(line.mrp),
          rate_paise: moneyPaise(line.rate),
          discount_bps: percentBps(line.discount),
          cgst_bps: percentBps(line.cgst),
          sgst_bps: percentBps(line.sgst),
        })),
      };
      const created = (await api.post<SalesOrder>(
        `/sales/documents/${uploadedDocument.intake_id}/review`,
        body,
      )).data;
      try {
        const reserved = (await api.post<SalesOrder>(
          `/sales/orders/${created.id}/reserve`,
          {client_operation_id: newId(), expected_order_version: created.version},
        )).data;
        const short = (reserved as SalesOrder & {shortages?: Array<{product: string; shortage: number}>}).shortages || [];
        const shortageMessage = short.length
          ? ` Partial stock: ${short.map(item => `${item.product} short ${item.shortage}`).join(", ")}. Available quantities can still be picked.`
          : "";
        return {order: reserved, reservationError: shortageMessage};
      } catch (error) {
        return {order: created, reservationError: errorMessage(error)};
      }
    },
    onSuccess: async ({order, reservationError}) => {
      setNotice(reservationError
        ? `Order ${order.document_number} created. ${reservationError}`
        : `Order ${order.document_number} created and stock reserved. Begin picking its allocations.`);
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

  const updateReviewLine = (index: number, patch: Partial<ReviewLine>) => {
    setReviewLines(previous => previous.map((line, position) => position === index ? {...line, ...patch} : line));
  };

  const onFileSelected = (event: ChangeEvent<HTMLInputElement>) => {
    const selected = Array.from(event.target.files || []);
    setFiles(selected);
    setUploadedDocument(null);
    setReviewLines([]);
    setProductSearch({});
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
    setCancelTarget(order);
    setCancelReason("");
    setCancelReturnAcknowledged(order.picked_quantity === 0);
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
      <section className="content outbound-order-detail">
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
                      {Boolean(line.shortage_quantity) && <span className="outbound-shortage">Short <b>{line.shortage_quantity}</b></span>}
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
                          <tr className={allocation.remaining_quantity === 0 ? "outbound-pick-complete" : ""} key={allocation.reservation_id}>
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
        {cancelTarget && <div className="printer-modal-backdrop" onMouseDown={event => {if (event.target === event.currentTarget) setCancelTarget(null);}}><section className="card pad outbound-cancel-dialog" role="dialog" aria-modal="true" aria-labelledby="cancel-order-title"><h2 id="cancel-order-title">Cancel order {cancelTarget.document_number}?</h2><p>Active reservations will be released. Any recorded picks need physical return confirmation.</p><label>Reason<textarea value={cancelReason} onChange={event => setCancelReason(event.target.value)} minLength={3} maxLength={500} rows={3}/></label>{cancelTarget.picked_quantity > 0 && <label className="outbound-cancel-ack"><input type="checkbox" checked={cancelReturnAcknowledged} onChange={event => setCancelReturnAcknowledged(event.target.checked)}/> I confirm picked goods have been physically returned and reconciled.</label>}<div className="outbound-order-actions"><button className="button light" onClick={() => setCancelTarget(null)} disabled={cancel.isPending}>Keep order</button><button className="button danger" disabled={cancel.isPending || cancelReason.trim().length < 3 || (cancelTarget.picked_quantity > 0 && !cancelReturnAcknowledged)} onClick={() => cancel.mutate({order: cancelTarget, reason: cancelReason.trim(), physicalReturnAcknowledged: cancelTarget.picked_quantity > 0}, {onSuccess: () => setCancelTarget(null)})}>{cancel.isPending ? "Cancelling…" : "Confirm cancellation"}</button></div>{cancel.isError && <Notice error={errorMessage(cancel.error)}/>}</section></div>}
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

      <article className="card pad outbound-entry">
        <div className="section-title"><span className="step">01</span><div><h2>Upload sales challan</h2><p>Upload the challan, packing slip, or both for one delivery. OCR extracts line items and matches products before stock is reserved.</p></div></div>
        <div className="outbound-upload-control">
          <input type="file" multiple accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg" onChange={onFileSelected}/>
          <button className="button primary" disabled={!files.length || upload.isPending} onClick={() => files.length > 0 && upload.mutate(files)}><FileUp size={15}/>{upload.isPending ? "Extracting…" : "Upload & extract"}</button>
        </div>
        {files.length > 0 && <div className="outbound-selected-files">{files.map(file => file.name).join(" · ")}</div>}
        {upload.isError && <Notice error={errorMessage(upload.error)}/>}
        {uploadedDocument && (
          <div className="outbound-review">
            <div className="outbound-review-head">
              <div>
                <h3>Extracted delivery lines</h3>
                <p>{uploadedDocument.extraction.document_number || "No challan number detected"} · {uploadedDocument.extraction.party_name || "Party not detected"} · {reviewLines.length} items</p>
                <small>{(uploadedDocument.extraction.document_format || "DELIVERY_CHALLAN").replaceAll("_", " ")} · {uploadedDocument.extraction.document_date || "Date not detected"} · Cases {uploadedDocument.extraction.cases ?? "—"}</small>
              </div>
              <div className="outbound-source-downloads">{uploadedDocument.source_files.map(source => (
                <button className="button light" key={source.intake_id} onClick={() => downloadFile(
                  `/sales/documents/${source.intake_id}/file`,
                  source.filename,
                ).catch(error => setNotice(errorMessage(error)))}><Download size={15}/>{uploadedDocument.source_files.length > 1 ? `Open ${source.filename}` : "Open original"}</button>
              ))}</div>
            </div>
            {uploadedDocument.extraction.warnings.map(warning => <div className="notice" key={warning}>{warning}</div>)}
            {productMatchQueries.some(query => query.isError) && <Notice error="A product lookup failed. Retry the product search before creating the order."/>}
            <div className="outbound-review-table-wrap">
              <table className="data-table outbound-review-table">
                <thead><tr><th>S.No.</th><th>Product on document</th><th>Pack</th><th>Manufacturer</th><th>Batch</th><th>Mfg.</th><th>Expiry</th><th>Qty</th><th>HSN</th><th>MRP</th><th>Rate</th><th>Dis %</th><th>CGST %</th><th>SGST %</th><th>Product match</th></tr></thead>
                <tbody>{reviewLines.map((line, index) => {
                const key = reviewLineKey(line);
                  const options = [...new Map([
                    ...line.product_candidates,
                  ...(productMatchesByLine.get(key) || []),
                  ].map(product => [product.id, product])).values()];
                  const chosen = options.find(product => String(product.id) === line.product_id);
                  return (
                    <tr className={line.product_id ? "outbound-match-row" : "outbound-match-row outbound-match-needed"} key={`review-${line.serial}-${index}`}>
                      <td>{line.serial}</td>
                      <td>{line.product_name || "Name not detected"}</td>
                      <td>{line.pack || "—"}</td>
                      <td>{line.manufacturer || "—"}</td>
                      <td>{line.batch_constraint || "—"}</td>
                      <td>{line.manufacturing_date || "—"}</td>
                      <td>{line.expiry || "—"}</td>
                      <td>{line.quantity || "—"}</td>
                      <td><input aria-label={`HSN line ${line.serial}`} value={line.hsn} onChange={event => updateReviewLine(index, {hsn: event.target.value})}/></td>
                      <td><input aria-label={`MRP line ${line.serial}`} inputMode="decimal" value={line.mrp} onChange={event => updateReviewLine(index, {mrp: event.target.value})}/></td>
                      <td><input aria-label={`Rate line ${line.serial}`} inputMode="decimal" value={line.rate} onChange={event => updateReviewLine(index, {rate: event.target.value})}/></td>
                      <td><input aria-label={`Discount line ${line.serial}`} inputMode="decimal" value={line.discount} onChange={event => updateReviewLine(index, {discount: event.target.value})}/></td>
                      <td><input aria-label={`CGST line ${line.serial}`} inputMode="decimal" value={line.cgst} onChange={event => updateReviewLine(index, {cgst: event.target.value})}/></td>
                      <td><input aria-label={`SGST line ${line.serial}`} inputMode="decimal" value={line.sgst} onChange={event => updateReviewLine(index, {sgst: event.target.value})}/></td>
                      <td>
                        {line.product_id ? (
                          <span className="outbound-match-confirmed">{chosen ? `${chosen.code} · ${chosen.name}` : "Matched automatically"}</span>
                        ) : (
                          <div className="outbound-product-resolution">
                            <input
                              aria-label={`Search product for line ${line.serial}`}
                              value={productSearch[key] ?? line.product_name}
                              onChange={event => setProductSearch(previous => ({...previous, [key]: event.target.value}))}
                              placeholder="Search product name or code"
                            />
                            <select
                              aria-label={`Resolve product for line ${line.serial}`}
                              value={line.product_id}
                              onChange={event => updateReviewLine(index, {product_id: event.target.value})}
                            >
                              <option value="">Select matching product</option>
                              {options.map(product => <option key={product.id} value={product.id}>{product.code} · {product.name}</option>)}
                            </select>
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}</tbody>
              </table>
            </div>
            <p className="outbound-pick-guidance">Extracted document values stay read-only. Only unmatched product identities need selection; customer names are kept from the challan without creating duplicate master records.</p>
            <div className="outbound-form-footer">
              <button className="button primary" disabled={
                review.isPending
                || !reviewLines.length
                || !uploadedDocument.extraction.party_name.trim()
                || reviewLines.some(line => !line.product_id || !positiveInteger(line.quantity))
              } onClick={() => review.mutate()}>
                {review.isPending ? "Creating order & reserving…" : "Create order & reserve stock"}
              </button>
            </div>
          </div>
        )}
      </article>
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
