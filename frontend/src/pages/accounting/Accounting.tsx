import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, FileText, Search } from "lucide-react";

import { Notice } from "../../components/common/Notice";
import { PageTitle } from "../../components/common/PageTitle";
import { api, type SalesOrder, type SalesOrdersPage } from "../../services/api";
import { errorMessage } from "../../utils/errorMessage";
import "../../styles/outbound.css";

const operationId = () => globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`;
async function downloadInvoice(id: number, name: string) {
  const response = await api.get(`/sales/orders/${id}/invoice.pdf`, {responseType: "blob"});
  const url = URL.createObjectURL(response.data);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `${name || `invoice-${id}`}.pdf`;
  anchor.click();
  URL.revokeObjectURL(url);
}

export function Accounting() {
  const client = useQueryClient();
  const [search, setSearch] = useState("");
  const [invoiceNumbers, setInvoiceNumbers] = useState<Record<number, string>>({});
  const [notice, setNotice] = useState("");
  const orders = useQuery({
    queryKey: ["accounting-orders", search],
    queryFn: async () => (await api.get<SalesOrdersPage>("/accounting/orders", {params: {search: search || undefined, page: 1, page_size: 100}})).data,
  });
  const issue = useMutation({
    mutationFn: async (order: SalesOrder) => (await api.post<{order: SalesOrder; invoice: {grand_total_paise: number}}>(`/sales/orders/${order.id}/invoice`, {
      client_operation_id: operationId(),
      expected_order_version: order.version,
      invoice_number: (invoiceNumbers[order.id] || `CF-${order.document_number}`).trim(),
    })).data,
    onSuccess: async result => {
      setNotice(`Invoice issued for ${result.order.document_number}. Grand total ₹${(result.invoice.grand_total_paise / 100).toFixed(2)}.`);
      await client.invalidateQueries({queryKey: ["accounting-orders"]});
    },
    onError: error => setNotice(errorMessage(error)),
  });
  const rows = (orders.data?.items || []).filter(order => ["PICKED", "DISPATCHED"].includes(order.status));

  return <section className="content accounting-page">
    <PageTitle eyebrow="ACCOUNTS · CUSTOMER BILLING" title="Updated sales orders & invoices" caption="Only verified picked quantities are billed. Rate, discount and GST are copied from the reviewed challan."/>
    {notice && <div className={issue.isError ? "notice error" : "notice"}>{notice}</div>}
    <article className="card pad">
      <label className="accounting-search"><Search size={18}/><input value={search} onChange={event => setSearch(event.target.value)} placeholder="Search challan, invoice, customer or order"/></label>
      {orders.isError && <Notice error="Accountant order register could not be loaded."/>}
      {!rows.length && !orders.isLoading && <div className="empty">No dispatched or verified orders match the search.</div>}
      {rows.map(order => <section className="accounting-order" key={order.id}>
        <header><div><small>Sales order · {order.status.replaceAll("_", " ")}</small><h2>{order.document_number}</h2><p>{order.customer_name} · {order.document_date || "No date"}</p></div><span className={order.billing_status === "ISSUED" ? "pill status-dispatched" : "pill status-reserved"}>{order.billing_status === "ISSUED" ? `BILL ${order.invoice_number}` : "BILL PENDING"}</span></header>
        <div className="accounting-table-wrap"><table className="data-table accounting-table"><thead><tr><th>Product / HSN</th><th>Batch</th><th>Requested PCS</th><th>Supplied PCS</th><th>Short PCS</th><th>MRP</th><th>Rate / PCS</th><th>Discount</th><th>CGST</th><th>SGST</th></tr></thead><tbody>{order.lines.map(line => <tr key={line.id}><td>{line.product}<small>{line.pack} · {line.hsn || line.product_code}</small></td><td>{line.batch_constraint || "FEFO"}</td><td>{line.quantity}</td><td>{line.picked_quantity}</td><td>{line.shortage_quantity || 0}</td><td>₹{(line.mrp_paise / 100).toFixed(2)}</td><td>₹{(line.rate_paise / 100).toFixed(2)}</td><td>{(line.discount_bps / 100).toFixed(2)}%</td><td>{(line.cgst_bps / 100).toFixed(2)}%</td><td>{(line.sgst_bps / 100).toFixed(2)}%</td></tr>)}</tbody></table></div>
        <div className="accounting-actions">{order.billing_status !== "ISSUED" ? <><label>Invoice number<input value={invoiceNumbers[order.id] ?? `CF-${order.document_number}`} onChange={event => setInvoiceNumbers(current => ({...current, [order.id]: event.target.value}))}/></label><button className="button primary" disabled={issue.isPending || !((invoiceNumbers[order.id] ?? `CF-${order.document_number}`).trim())} onClick={() => issue.mutate(order)}><FileText size={15}/>{issue.isPending ? "Issuing…" : "Issue bill & create PDF"}</button></> : <button className="button light" onClick={() => void downloadInvoice(order.id, order.invoice_number || "invoice").catch(error => setNotice(errorMessage(error)))}><Download size={15}/> Download invoice PDF</button>}
          {order.source_documents?.map(source => <a className="button light" key={source.intake_id} href="#" onClick={event => {event.preventDefault();void api.get(`/sales/documents/${source.intake_id}/file`, {responseType: "blob"}).then(response => {const url=URL.createObjectURL(response.data);const a=document.createElement("a");a.href=url;a.download=source.filename;a.click();URL.revokeObjectURL(url);}).catch(error => setNotice(errorMessage(error)));}}><Download size={15}/> Source challan</a>)}
        </div>
      </section>)}
      {orders.isLoading && <div className="empty">Loading picked orders…</div>}
    </article>
  </section>;
}
