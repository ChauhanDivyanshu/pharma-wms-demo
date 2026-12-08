import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, Search } from "lucide-react";
import { api } from "../../services/api";
import { PageTitle } from "../../components/common/PageTitle";
import { Notice } from "../../components/common/Notice";
import { errorMessage } from "../../utils/errorMessage";
import "../../styles/reports.css";

type Report = {
  id: string;
  label: string;
  path: string;
  permission: string;
  searchable?: boolean;
  dates?: boolean;
  statusFilter?: boolean;
};
type ReportRow = Record<string, unknown>;
type ReportPage = { items: ReportRow[]; total: number; page: number; page_size: number };
type Capabilities = { unsupported_metrics: Record<string, string> };

const reports: Report[] = [
  {id:"inventory", label:"Inventory", path:"inventory", permission:"inventory.read", searchable:true},
  {id:"expiry", label:"Expiry", path:"expiry", permission:"inventory.read", dates:true},
  {id:"low-stock", label:"Low stock", path:"low-stock", permission:"inventory.read", searchable:true},
  {id:"inward", label:"Inward", path:"inward", permission:"grn.read", searchable:true, statusFilter:true},
  {id:"dispatches", label:"Dispatches", path:"dispatches", permission:"sales.read", searchable:true, dates:true, statusFilter:true},
  {id:"stock-movements", label:"Stock movements", path:"stock-movements", permission:"inventory.read", searchable:true, dates:true},
  {id:"location-movements", label:"Location movements", path:"location-movements", permission:"storage.read", searchable:true, dates:true},
  {id:"carton-movements", label:"Carton movements", path:"carton-movements", permission:"storage.read", searchable:true, dates:true},
  {id:"variances", label:"Receiving variances", path:"variances", permission:"variances.read", searchable:true, dates:true, statusFilter:true},
  {id:"rfid-tags", label:"RFID tags", path:"rfid-tags", permission:"rfid.read", searchable:true, statusFilter:true},
  {id:"label-prints", label:"Label print jobs", path:"label-prints", permission:"printer.read", searchable:true, dates:true, statusFilter:true},
];

const statusOptions: Record<string, string[]> = {
  inward:["REVIEW","RECEIVING","POSTED"],
  dispatches:["DRAFT","RESERVED","PICKING","PICKED","DISPATCHED","CANCELLED"],
  variances:["OPEN","UNDER_REVIEW","RESOLVED"],
  "rfid-tags":["GENERATED"],
  "label-prints":["SUBMITTED","DEVICE_CONFIRMED","FAILED","UNKNOWN"],
};

const columnLabel = (key: string) => key.replace(/_/g, " ");
const cellText = (value: unknown) => {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}T/.test(value)) {
    const parsed = new Date(value);
    if (!Number.isNaN(parsed.getTime())) return parsed.toLocaleString("en-IN", {timeZone:"Asia/Kolkata"});
  }
  return String(value);
};

export function Reports({permissions}: {permissions: string[]}) {
  const availableReports = useMemo(
    () => reports.filter(report => permissions.includes(report.permission)),
    [permissions],
  );
  const [selectedId, setSelectedId] = useState("inventory");
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [page, setPage] = useState(1);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState("");
  const report = availableReports.find(item => item.id === selectedId) ?? availableReports[0];
  const invalidDates = Boolean(report?.dates && from && to && from > to);

  useEffect(() => {
    if (!availableReports.some(item => item.id === selectedId)) {
      setSelectedId(availableReports[0]?.id ?? "");
    }
  }, [availableReports, selectedId]);

  const params = useMemo(() => ({
    q: report?.searchable && search ? search : undefined,
    status: report?.statusFilter && status ? status : undefined,
    date_from: report?.dates && from ? from : undefined,
    date_to: report?.dates && to ? to : undefined,
    page,
    page_size: 50,
  }), [report, search, status, from, to, page]);

  const result = useQuery({
    queryKey:["reports", report?.path, params],
    queryFn:async () => (await api.get<ReportPage>(`/reports/${report?.path}`, {params})).data,
    enabled:Boolean(report) && !invalidDates,
  });
  const capabilities = useQuery({
    queryKey:["report-capabilities"],
    queryFn:async () => (await api.get<Capabilities>("/reports/capabilities")).data,
    enabled:Boolean(availableReports.length),
  });
  const clearFilters = () => {
    setSearchInput("");
    setSearch("");
    setStatus("");
    setFrom("");
    setTo("");
    setPage(1);
  };
  const submitSearch = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSearch(searchInput.trim());
    setPage(1);
  };
  const selectReport = (id: string) => {
    setSelectedId(id);
    setStatus("");
    setFrom("");
    setTo("");
    setPage(1);
  };
  const exportCsv = async () => {
    if (!report || invalidDates) return;
    setExporting(true);
    setExportError("");
    try {
      const response = await api.get<Blob>(`/reports/${report.path}`, {
        params:{...params, page:1, page_size:200, format:"csv"},
        responseType:"blob",
      });
      const url = URL.createObjectURL(response.data);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `${report.id}-report-${new Date().toISOString().slice(0, 10)}.csv`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
    } catch (error) {
      setExportError(errorMessage(error));
    } finally {
      setExporting(false);
    }
  };
  const columns = result.data?.items[0] ? Object.keys(result.data.items[0]) : [];
  const pageCount = Math.max(1, Math.ceil((result.data?.total ?? 0) / 50));

  return <section className="content reports-page">
    <PageTitle eyebrow="OPERATIONAL REPORTING" title="Reports" caption="View and export records saved in the WMS database." action={<button className="button secondary" onClick={() => void exportCsv()} disabled={!report || exporting || invalidDates || result.isError}><Download size={16}/>{exporting ? "Exporting…" : "Export CSV"}</button>}/>
    {!availableReports.length && <Notice error="Your assigned roles do not grant access to any report."/>}
    {report && <>
      <label className="reports-picker">Report
        <select value={report.id} onChange={event => selectReport(event.target.value)}>
          {availableReports.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
        </select>
      </label>
      <form className="reports-filters card" onSubmit={submitSearch}>
        {report.searchable && <label className="reports-search"><Search size={16}/><input aria-label="Search report rows" placeholder="Search report records" value={searchInput} onChange={event => setSearchInput(event.target.value)}/></label>}
        {report.statusFilter && <label>Status
          <select value={status} onChange={event => {setStatus(event.target.value); setPage(1);}}>
            <option value="">All statuses</option>
            {(statusOptions[report.id] ?? []).map(option => <option key={option} value={option}>{option.replace(/_/g, " ")}</option>)}
          </select>
        </label>}
        {report.dates && <>
          <label>From date<input type="date" value={from} onChange={event => {setFrom(event.target.value); setPage(1);}}/></label>
          <label>To date<input type="date" value={to} onChange={event => {setTo(event.target.value); setPage(1);}}/></label>
        </>}
        {report.searchable && <button className="button primary" type="submit">Search</button>}
        <button className="button light" type="button" onClick={clearFilters}>Clear filters</button>
      </form>
      {invalidDates && <Notice error="The from date must be on or before the to date."/>}
      {exportError && <Notice error={exportError}/>}
      {result.isError && <Notice error={errorMessage(result.error)}/>}
      {result.isLoading && !invalidDates && <div className="card empty">Loading report…</div>}
      <div className="card table-card reports-table">
        <div className="reports-count">{result.data?.total.toLocaleString("en-IN") ?? "—"} matching records</div>
        <div className="table-scroll"><table><thead><tr>{columns.map(column => <th key={column}>{columnLabel(column)}</th>)}</tr></thead><tbody>
          {result.data?.items.map((row, index) => <tr key={String(row.id ?? row.batch_id ?? row.document_id ?? index)}>
            {columns.map(column => <td key={column}>{cellText(row[column])}</td>)}
          </tr>)}
        </tbody></table></div>
        {!result.isLoading && !result.isError && !result.data?.items.length && <div className="empty">No records match these filters.</div>}
        <div className="reports-pagination">
          <span>Page {page} of {pageCount}</span>
          <div className="reports-actions">
            <button className="button light" disabled={page <= 1 || result.isFetching} onClick={() => setPage(current => current - 1)}>Previous</button>
            <button className="button light" disabled={page >= pageCount || result.isFetching} onClick={() => setPage(current => current + 1)}>Next</button>
          </div>
        </div>
      </div>
      {capabilities.data && Object.entries(capabilities.data.unsupported_metrics).length > 0 && <details className="reports-limitations">
        <summary>Data limitations</summary>
        <ul>{Object.entries(capabilities.data.unsupported_metrics).map(([name, description]) => <li key={name}><strong>{name.replace(/_/g, " ")}</strong>: {description}</li>)}</ul>
      </details>}
    </>}
  </section>;
}
