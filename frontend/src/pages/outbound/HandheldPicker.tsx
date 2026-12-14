import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Search } from "lucide-react";

import { Notice } from "../../components/common/Notice";
import { PageTitle } from "../../components/common/PageTitle";
import { api, type HandheldAuditLog, type HandheldOrder, type HandheldOrdersPage } from "../../services/api";
import { errorMessage } from "../../utils/errorMessage";
import "../../styles/outbound.css";

const opId = () => globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`;

/** Handheld-friendly picker client. Writes use the same server stock reservation and audit APIs. */
export function HandheldPicker() {
  const client = useQueryClient();
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("OPEN");
  const [orderId, setOrderId] = useState<number | null>(null);
  const [quantities, setQuantities] = useState<Record<number, string>>({});
  const [epcs, setEpcs] = useState<Record<number, string>>({});
  const [zeroStockChecks, setZeroStockChecks] = useState<Record<number, boolean>>({});
  const [notice, setNotice] = useState("");
  const orders = useQuery({
    queryKey: ["handheld-orders", search, statusFilter],
    queryFn: async () => (await api.get<HandheldOrdersPage>("/handheld/orders/search", {params: {search: search || undefined, status: statusFilter, page: 1, page_size: 50}})).data,
  });
  const detail = useQuery({
    queryKey: ["sales-order", orderId],
    enabled: orderId !== null,
    queryFn: async () => (await api.get<HandheldOrder>(`/handheld/orders/${orderId}`)).data,
  });
  const audit = useQuery({
    queryKey: ["handheld-audit", orderId],
    enabled: orderId !== null,
    queryFn: async () => (await api.get<HandheldAuditLog>(`/handheld/orders/${orderId}/audit`)).data,
  });
  const pick = useMutation({
    mutationFn: async ({order}: {order: HandheldOrder}) => {
      const lines = order.lines.flatMap(line => line.allocations.map(allocation => ({
        reservation_id: allocation.reservation_id,
        actual_quantity: Number(quantities[allocation.reservation_id] ?? allocation.quantity),
        scanned_epc: epcs[allocation.reservation_id]?.trim() || null,
      })));
      const submitted = (await api.post<HandheldOrder>(`/handheld/orders/${order.id}/submit`, {
        client_event_id: opId(),
        expected_order_version: order.version,
        device_id: navigator.userAgent.slice(0, 75) || "handheld",
        lines,
        verified_zero_stock_line_ids: order.lines.filter(line => line.allocations.length === 0).map(line => line.id),
      })).data;
      if (submitted.picked_quantity > 0) {
        await api.post(`/sales/orders/${order.id}/dispatch`, {
          client_operation_id: opId(),
          expected_order_version: submitted.version,
          operator_confirmation: true,
        });
        return (await api.get<HandheldOrder>(`/handheld/orders/${order.id}`)).data;
      }
      return submitted;
    },
    onSuccess: async order => {
      setNotice(order.status === "DISPATCHED" ? "Pick verified and dispatched. Accountant can issue the bill." : "Zero-stock result saved. Accountant can review the requested quantity and shortage.");
      setQuantities({});
      setEpcs({});
      setZeroStockChecks({});
      client.setQueryData(["sales-order", order.id], order);
      await client.invalidateQueries({queryKey: ["handheld-orders"]});
      await client.invalidateQueries({queryKey: ["handheld-audit", order.id]});
    },
    onError: error => {
      setNotice(errorMessage(error));
      void client.invalidateQueries({queryKey: ["handheld-orders"]});
      if (orderId !== null) {
        void client.invalidateQueries({queryKey: ["sales-order", orderId]});
        void client.invalidateQueries({queryKey: ["handheld-audit", orderId]});
      }
    },
  });
  const selected = detail.data;
  const unallocatedLines = selected?.lines.filter(line => line.allocations.length === 0) ?? [];
  const countsValid = Boolean(selected?.lines.length)
    && Boolean(selected?.lines.every(line => line.allocations.every(allocation => {
      const text = quantities[allocation.reservation_id] ?? String(allocation.quantity);
      const amount = Number(text);
      return /^\d+$/.test(text) && Number.isSafeInteger(amount) && amount >= 0 && amount <= allocation.quantity;
    })))
    && unallocatedLines.every(line => zeroStockChecks[line.id] === true);

  return <section className="content handheld-picker">
    <PageTitle eyebrow="HANDHELD - OUTBOUND PICKING" title="Pick sales order" caption="Search an order, scan its source carton, and record the actual quantity picked."/>
    {notice && <div className={pick.isError ? "notice error" : "notice"}>{notice}</div>}
    <article className="card pad">
      <div className="handheld-search-row">
        <label className="handheld-search"><Search size={18}/><input value={search} onChange={event => setSearch(event.target.value)} placeholder="Search challan, customer, product, batch, order"/></label>
        <label className="handheld-filter">Status<select value={statusFilter} onChange={event => setStatusFilter(event.target.value)}><option value="OPEN">All open picks</option><option value="RESERVED">Reserved</option><option value="PICKING">In progress</option><option value="DRAFT">No stock reserved</option></select></label>
      </div>
      {orders.isError && <Notice error="Sales orders could not be loaded."/>}
      <div className="handheld-order-list">{orders.data?.items.map(order => <button className={orderId === order.id ? "handheld-order selected" : "handheld-order"} key={order.id} onClick={() => {setOrderId(order.id);setNotice("");setZeroStockChecks({});}}><strong>{order.document_number} | {order.customer_name}</strong><span>{order.status === "DRAFT" ? "NO STOCK RESERVED" : order.status.replaceAll("_", " ")} | {order.line_count} lines | {order.picked_quantity}/{order.allocated_quantity} picked</span></button>)}</div>
      {orders.isLoading && <div className="empty">Loading orders...</div>}
      {!orders.isLoading && !orders.isError && !orders.data?.items.length && <div className="empty">No orders in this queue. Reserve eligible stock in Sales & dispatch first; cancelled and already dispatched orders are not pickable.</div>}
    </article>
    {selected && <article className="card pad handheld-lines"><h2>{selected.document_number}</h2><p>{selected.customer_name} | requested {selected.required_quantity} | allocated {selected.allocated_quantity}</p>
      {selected.lines.map(line => <section className="handheld-line" key={line.id}><h3>{line.product}</h3><p>{line.pack} | Batch {line.batch_constraint || "FEFO allocated"} | requested {line.quantity} PCS | picked {line.picked_quantity} PCS{line.shortage_quantity ? ` | shortage ${line.shortage_quantity} PCS` : ""}</p>
        {!line.allocations.length && <label className="handheld-zero-stock"><input type="checkbox" checked={zeroStockChecks[line.id] === true} onChange={event => setZeroStockChecks(current => ({...current, [line.id]: event.target.checked}))}/> I physically checked this product line and confirmed no stock is available.</label>}
        {line.allocations.map(allocation => <div className="handheld-allocation" key={allocation.reservation_id}><div><strong>{allocation.batch}</strong><span>{allocation.location?.name || "Warehouse location"} | {allocation.quantity} PCS reserved</span>{allocation.carton_epc && <code>Expected carton EPC {allocation.carton_epc}</code>}</div><label>Final counted PCS (full pack)<input type="number" min="0" max={allocation.quantity} inputMode="numeric" value={quantities[allocation.reservation_id] ?? String(allocation.quantity)} onChange={event => setQuantities(current => ({...current, [allocation.reservation_id]: event.target.value}))}/></label><label>Scan carton EPC<input value={epcs[allocation.reservation_id] ?? ""} onChange={event => setEpcs(current => ({...current, [allocation.reservation_id]: event.target.value}))} placeholder="Scan the source carton EPC"/></label></div>)}
      </section>)}
      <p className="handheld-footnote">Count PCS using the challan quantity unit (one PCS is one complete pack shown above). This screen does not split a pack into inner strips, pouches or tablets. Counts above reserved PCS are rejected. Unpicked holds are released, and inventory changes only when a non-zero confirmed pick is dispatched.</p>
      {selected.status !== "CANCELLED" && selected.status !== "DISPATCHED" && <button className="button primary handheld-submit" disabled={pick.isPending || !countsValid} onClick={() => pick.mutate({order: selected})}>{pick.isPending ? "Submitting verified counts..." : selected.allocated_quantity === 0 ? "Submit verified zero-stock result" : "Submit verified pick & dispatch"}</button>}
      <section className="handheld-audit"><h3>Handheld audit trail</h3>{audit.isLoading && <p>Loading audit events...</p>}{audit.data?.items.length ? audit.data.items.slice(0, 12).map(event => <div key={event.id}><strong>{event.action.replaceAll("_", " ")}</strong><span>{event.actor || "System"} | {event.source}{event.device_id ? ` | ${event.device_id}` : ""} | {new Date(event.created_at).toLocaleString()}</span><small>{event.reason}{event.quantity_delta ? ` | ${event.quantity_delta > 0 ? "+" : ""}${event.quantity_delta}` : ""}</small></div>) : !audit.isLoading && <p>No audit events yet.</p>}</section>
    </article>}
  </section>;
}
