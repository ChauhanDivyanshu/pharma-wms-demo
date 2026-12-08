import { useEffect, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocation, useNavigate } from "react-router-dom";
import { ArrowLeft, ArrowRight, Download, Search, X } from "lucide-react";
import { api } from "../../services/api";
import { PageTitle } from "../../components/common/PageTitle";
import { Notice } from "../../components/common/Notice";
import { errorMessage } from "../../utils/errorMessage";
import "../../styles/warehouse-updates.css";

type ResolutionStatus = "OPEN" | "UNDER_REVIEW" | "RESOLVED";
type Variance = {
  id: number; grn_id: number; grn_number: string; invoice_number: string; supplier: string;
  grn_line_id: number; carton_id: number | null; carton_code: string; product_id: number; product: string;
  product_code: string; batch: string; expiry_date: string; expected_quantity: number;
  actual_quantity: number; variance_quantity: number; shortage_quantity: number; excess_quantity: number;
  variance_type: "SHORTAGE" | "EXCESS"; reason: string; status: ResolutionStatus;
  verified_by: string; detected_at: string; resolved_by: string | null; resolved_at: string | null;
  resolution_remarks: string;
};
type VarianceList = {items: Variance[]; total: number; page: number; page_size: number};
type VarianceSummary = {total: number; open: number; under_review: number; resolved: number; shortage: number; excess: number; shortage_quantity: number; excess_quantity: number};
type HistoryEvent = {id: number; action: string; operator: string; created_at: string; before: Record<string, unknown>; after: Record<string, unknown>};
type Detail = Variance & {history?: HistoryEvent[]};
const number = (value: number | undefined) => value === undefined ? "—" : value.toLocaleString("en-IN");
const dateTime = (value: string | null) => value ? new Date(value).toLocaleString() : "—";
const formatStatus = (value: string) => value.replace(/_/g, " ");

export function VarianceReports() {
  const navigate = useNavigate();
  const location = useLocation();
  const initialSearch = new URLSearchParams(location.search).get("q") || "";
  const client = useQueryClient();
  const [searchInput, setSearchInput] = useState(initialSearch);
  const [q, setQ] = useState(initialSearch);
  const [type, setType] = useState("");
  const [status, setStatus] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [page, setPage] = useState(1);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [resolutionStatus, setResolutionStatus] = useState<ResolutionStatus>("UNDER_REVIEW");
  const [remarks, setRemarks] = useState("");
  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useState("");
  const [exporting, setExporting] = useState(false);
  useEffect(() => {
    const value = new URLSearchParams(location.search).get("q") || "";
    setSearchInput(value); setQ(value); setPage(1);
  }, [location.search]);
  const invalidDates = Boolean(from && to && from > to);
  const filters = {q: q || undefined, type: type || undefined, status: status || undefined, date_from: from || undefined, date_to: to || undefined};
  const list = useQuery({queryKey: ["variances", filters, page], queryFn: async () => (await api.get<VarianceList>("/variances", {params: {...filters, page, page_size: 25}})).data, enabled: !invalidDates});
  const summary = useQuery({queryKey: ["variance-summary"], queryFn: async () => (await api.get<VarianceSummary>("/variances/summary")).data});
  const detail = useQuery({queryKey: ["variance-detail", selectedId], queryFn: async () => (await api.get<Detail>(`/variances/${selectedId}`)).data, enabled: selectedId !== null});
  const update = useMutation({
    mutationFn: async () => {
      if (selectedId === null) throw new Error("Select a variance first.");
      if (remarks.trim().length < 3) throw new Error("Enter a resolution or review remark of at least 3 characters.");
      return api.patch(`/variances/${selectedId}`, {status: resolutionStatus, remarks: remarks.trim()});
    },
    onSuccess: async () => {
      setActionError(""); setNotice("Variance status updated. Inventory quantities are unchanged."); setRemarks("");
      await Promise.all([client.invalidateQueries({queryKey: ["variances"]}), client.invalidateQueries({queryKey: ["variance-summary"]}), client.invalidateQueries({queryKey: ["variance-detail", selectedId]})]);
    },
    onError: error => {setNotice(""); setActionError(errorMessage(error));},
  });
  const select = (item: Variance) => {
    setSelectedId(item.id); setResolutionStatus(item.status === "RESOLVED" ? "RESOLVED" : "UNDER_REVIEW");
    setRemarks(""); setActionError(""); setNotice("");
  };
  const submitSearch = (event: FormEvent) => {event.preventDefault(); setQ(searchInput.trim()); setPage(1);};
  const clearFilters = () => {setSearchInput(""); setQ(""); setType(""); setStatus(""); setFrom(""); setTo(""); setPage(1);};
  const exportCsv = async () => {
    setExporting(true); setActionError("");
    try {
      const response = await api.get<Blob>("/variances/export", {params: filters, responseType: "blob"});
      const url = URL.createObjectURL(response.data);
      const anchor = document.createElement("a"); anchor.href = url; anchor.download = `grn-variances-${new Date().toISOString().slice(0, 10)}.csv`;
      document.body.appendChild(anchor); anchor.click(); anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
    } catch (error) {setActionError(errorMessage(error));}
    finally {setExporting(false);}
  };
  const pageCount = Math.max(1, Math.ceil((list.data?.total || 0) / 25));
  const selected = detail.data;

  return <section className="content variance-reports-page">
    <PageTitle eyebrow="REPORTS & MONITORING" title="Variance & reports" caption="Track shortages and excess quantities by GRN, carton, product and batch." action={<button className="button secondary" onClick={() => void exportCsv()} disabled={exporting || invalidDates || list.isError}><Download size={16}/>{exporting ? "Exporting…" : "Export filtered CSV"}</button>}/>
    {actionError && <Notice error={actionError}/>}
    {notice && <div className="notice" role="status">{notice}</div>}
    {summary.isError && <Notice error="Variance summary could not be loaded. Your account needs report access."/>}
    <div className="wh-metrics">
      {[["Total cases", summary.data?.total], ["Open", summary.data?.open], ["Under review", summary.data?.under_review], ["Resolved", summary.data?.resolved], ["Shortage cases", summary.data?.shortage], ["Excess cases", summary.data?.excess]].map(([label, value]) => <article className="card wh-metric" key={String(label)}><span>{label}</span><strong>{number(value as number | undefined)}</strong></article>)}
    </div>
    <p className="wh-explanation">Summary cards cover all variance records. Table and CSV follow the filters below. Closing a variance records its resolution; any stock correction requires a separate authorized inventory transaction.</p>
    <article className="card table-card wh-section">
      <form className="wh-filters" onSubmit={submitSearch}>
        <label className="wh-search"><Search size={16}/><input value={searchInput} onChange={event => setSearchInput(event.target.value)} aria-label="Search GRN variance records" placeholder="GRN, invoice, supplier, product, batch or carton"/></label>
        <button className="button primary" type="submit">Search</button>
        <label>Variance<select value={type} onChange={event => {setType(event.target.value); setPage(1);}}><option value="">All types</option><option value="SHORTAGE">Shortage</option><option value="EXCESS">Excess</option></select></label>
        <label>Status<select value={status} onChange={event => {setStatus(event.target.value); setPage(1);}}><option value="">All statuses</option><option value="OPEN">Open</option><option value="UNDER_REVIEW">Under review</option><option value="RESOLVED">Resolved</option></select></label>
        <label>From date<input type="date" value={from} onChange={event => {setFrom(event.target.value); setPage(1);}}/></label>
        <label>To date<input type="date" value={to} onChange={event => {setTo(event.target.value); setPage(1);}}/></label>
        <button className="button light" type="button" onClick={clearFilters}>Clear</button>
      </form>
      {invalidDates && <Notice error="The from date must be on or before the to date."/>}
      {list.isError && <Notice error={errorMessage(list.error)}/>}
      {list.isLoading && !invalidDates && <div className="empty">Loading variance records…</div>}
      <div className="table-scroll"><table><thead><tr><th>GRN / carton</th><th>Supplier / invoice</th><th>Product / batch</th><th>Expected</th><th>Actual</th><th>Variance</th><th>Status</th><th>Verified by / date</th><th></th></tr></thead><tbody>
        {!invalidDates && list.data?.items.map(item => <tr key={item.id}>
          <td><strong>{item.grn_number}</strong><small className="mono">{item.carton_code}</small></td>
          <td>{item.supplier || "—"}<small>{item.invoice_number}</small></td>
          <td><strong>{item.product}</strong><small>{item.product_code} · {item.batch} · Exp {item.expiry_date}</small></td>
          <td>{number(item.expected_quantity)}</td><td>{number(item.actual_quantity)}</td>
          <td><span className={`wh-status ${item.variance_type === "SHORTAGE" ? "shortage" : "warning"}`}>{item.variance_quantity > 0 ? "+" : ""}{number(item.variance_quantity)} {item.variance_type.toLowerCase()}</span></td>
          <td><span className={`wh-status ${item.status === "RESOLVED" ? "success" : "warning"}`}>{formatStatus(item.status)}</span></td>
          <td>{item.verified_by || "—"}<small>{dateTime(item.detected_at)}</small></td>
          <td><button className="button light" onClick={() => select(item)}>View / resolve</button></td>
        </tr>)}
      </tbody></table></div>
      {!invalidDates && !list.isLoading && !list.isError && !list.data?.items.length && <div className="empty">No variances match these filters.</div>}
      <div className="wh-pagination"><span>{number(list.data?.total)} matching records · Page {page} of {pageCount}</span><div className="wh-actions"><button className="button light" disabled={page <= 1 || list.isFetching || invalidDates} onClick={() => setPage(page - 1)}><ArrowLeft size={14}/> Previous</button><button className="button light" disabled={page >= pageCount || list.isFetching || invalidDates} onClick={() => setPage(page + 1)}>Next <ArrowRight size={14}/></button></div></div>
    </article>
    {selectedId !== null && <article className="card pad wh-section" aria-label="Variance details">
      <div className="card-heading"><div><div className="eyebrow">VARIANCE #{selectedId}</div><h2>{selected?.product || "Variance detail"}</h2></div><button className="button light" onClick={() => {setSelectedId(null); setActionError("");}} aria-label="Close variance details"><X size={16}/></button></div>
      {detail.isLoading && <div className="empty">Loading audit record…</div>}
      {detail.isError && <Notice error={errorMessage(detail.error)}/>}
      {selected && <>
        <div className="wh-detail-grid">
          <div><span>GRN / carton</span><strong>{selected.grn_number} · {selected.carton_code}</strong></div>
          <div><span>Supplier / invoice</span><strong>{selected.supplier || "—"} · {selected.invoice_number}</strong></div>
          <div><span>Product code / batch / expiry</span><strong>{selected.product_code} · {selected.batch} · {selected.expiry_date}</strong></div>
          <div><span>Expected → physically received</span><strong>{number(selected.expected_quantity)} → {number(selected.actual_quantity)} · {number(Math.abs(selected.variance_quantity))} {selected.variance_type.toLowerCase()}</strong></div>
          <div><span>Verification remark</span><strong>{selected.reason || "—"}</strong></div>
          <div><span>Verified by</span><strong>{selected.verified_by || "—"} · {dateTime(selected.detected_at)}</strong></div>
          <div><span>Current status</span><strong>{formatStatus(selected.status)}</strong></div>
          <div><span>Last resolution</span><strong>{selected.resolution_remarks || "—"}</strong><small>{selected.resolved_by || ""} {selected.resolved_at ? `· ${dateTime(selected.resolved_at)}` : ""}</small></div>
        </div>
        <button className="button secondary" onClick={() => navigate(`/inward?grn=${selected.grn_id}`)}>Open GRN receiving record <ArrowRight size={14}/></button>
        <form className="wh-resolution" onSubmit={event => {event.preventDefault(); update.mutate();}}>
          <h3>Record review or resolution</h3>
          <p>Warehouse receiving permission is required. The backend checks authorization before saving.</p>
          <label>New status<select value={resolutionStatus} onChange={event => setResolutionStatus(event.target.value as ResolutionStatus)}><option value="OPEN">Open</option><option value="UNDER_REVIEW">Under review</option><option value="RESOLVED">Resolved</option></select></label>
          <label>Remarks<textarea value={remarks} onChange={event => setRemarks(event.target.value)} rows={3} minLength={3} maxLength={500} required placeholder="Record supplier follow-up, physical recount or the agreed resolution."/></label>
          <button className="button primary" disabled={update.isPending || remarks.trim().length < 3}>{update.isPending ? "Saving…" : "Save status and remark"}</button>
        </form>
        {selected.history && <div className="wh-audit"><h3>Audit history</h3>{selected.history.map((event, index) => <div className="wh-history-row" key={event.id || index}><strong>{formatStatus(event.action)}</strong><span>{typeof event.after.remarks === "string" ? event.after.remarks : typeof event.after.reason === "string" ? event.after.reason : "Recorded receiving change"}</span><small>{dateTime(event.created_at)} · {event.operator}</small><details><summary>View recorded change</summary><pre className="wh-audit-json">{JSON.stringify({before: event.before, after: event.after}, null, 2)}</pre></details></div>)}{selected.history.length === 0 && <p>No additional status changes recorded.</p>}</div>}
      </>}
    </article>}
  </section>;
}
