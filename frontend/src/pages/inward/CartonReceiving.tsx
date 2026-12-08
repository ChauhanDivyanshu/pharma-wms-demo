import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { AlertTriangle, ArrowLeft, Check, Printer, Search } from "lucide-react";
import { api, type GrnReceiving, type ReceivingCarton, type ReceivingHistoryEvent } from "../../services/api";
import { loadCartonLabel } from "../../services/labelData";
import type { PrintLabelJob } from "../../services/printer";
import { TrackedLabelPrintDialog } from "../../components/printing/TrackedLabelPrintDialog";
import { PageTitle } from "../../components/common/PageTitle";
import { Notice } from "../../components/common/Notice";
import { errorMessage } from "../../utils/errorMessage";
import "../../styles/receiving.css";

type Draft = { quantity: string; reason: string; acknowledged: boolean; present: boolean };

export function CartonReceiving({ grn }: { grn: GrnReceiving }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const history = useQuery({
    queryKey: ["grn-history", grn.id],
    queryFn: async () => (await api.get<ReceivingHistoryEvent[]>(`/grn/${grn.id}/history`)).data,
  });
  const [drafts, setDrafts] = useState<Record<number, Draft>>({});
  const [editing, setEditing] = useState<Record<number, boolean>>({});
  const [filter, setFilter] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loadingLabels, setLoadingLabels] = useState(false);
  const [jobs, setJobs] = useState<PrintLabelJob[] | null>(null);
  const hasOpenEdits = Object.values(editing).some(Boolean);
  const isPosted = grn.status === "POSTED";
  const verified = grn.cartons.filter(carton => carton.verified).length;
  const varianceCount = grn.cartons.filter(carton => carton.verified && Number(carton.variance_quantity) !== 0).length;
  const printables = grn.cartons.filter(carton => carton.printable);
  const canReceive = grn.can_receive ?? (
    grn.cartons.length === grn.expected_cartons && verified === grn.expected_cartons
  );
  const visible = grn.cartons.filter(carton =>
    `${carton.carton_code} ${carton.product} ${carton.product_code} ${carton.batch}`.toLowerCase().includes(filter.toLowerCase().trim()),
  );
  const savedDraft = (carton: ReceivingCarton): Draft => ({
    quantity: carton.actual_quantity == null ? "" : String(carton.actual_quantity),
    reason: carton.reason || "", acknowledged: false, present: carton.physically_present !== false,
  });
  const draftFor = (carton: ReceivingCarton): Draft => drafts[carton.id] ?? savedDraft(carton);
  const clearDraft = (cartonId: number) => setDrafts(current => {
    const next = { ...current }; delete next[cartonId]; return next;
  });
  const updateDraft = (carton: ReceivingCarton, patch: Partial<Draft>) =>
    setDrafts(current => ({ ...current, [carton.id]: { ...(current[carton.id] ?? savedDraft(carton)), ...patch } }));

  const verify = useMutation({
    mutationFn: async ({ carton, draft }: {carton: ReceivingCarton; draft: Draft}) => {
      const quantity = draft.present ? Number(draft.quantity) : 0;
      if ((draft.present && draft.quantity.trim() === "") || !Number.isSafeInteger(quantity) || quantity < 0) {
        throw new Error("Enter the physically counted whole quantity, including zero when appropriate.");
      }
      const hasVariance = quantity !== carton.expected_quantity;
      if (hasVariance && (!draft.acknowledged || draft.reason.trim().length < 3)) {
        throw new Error("Enter a variance reason and acknowledge the shortage or excess.");
      }
      setError("");
      return api.post(`/grn/${grn.id}/cartons/${carton.id}/verify`, {
        actual_quantity: quantity, physically_present: draft.present,
        acknowledge_variance: draft.acknowledged, reason: draft.reason.trim(),
      });
    },
    onSuccess: async (_data, { carton }) => {
      await queryClient.invalidateQueries();
      clearDraft(carton.id);
      setEditing(current => ({ ...current, [carton.id]: false }));
      setNotice(`${carton.carton_code} verified. Actual quantity and any variance are saved.`);
    },
    onError: err => setError(errorMessage(err)),
  });
  const receive = useMutation({
    mutationFn: async () => {
      if (hasOpenEdits) throw new Error("Save or cancel every verification edit before completing the receipt.");
      setError(""); return api.post(`/grn/${grn.id}/receive`);
    },
    onSuccess: async () => {
      setNotice("Receipt posted using actual quantities. Confirm the physical rack/bin in A–Z storage.");
      await queryClient.invalidateQueries();
    },
    onError: err => setError(errorMessage(err)),
  });
  const openPrint = async (cartons: ReceivingCarton[]) => {
    if (hasOpenEdits) { setError("Save or cancel the open verification edits before printing labels."); return; }
    setError(""); setLoadingLabels(true);
    try { setJobs(await Promise.all(cartons.map(carton => loadCartonLabel(carton.id)))); }
    catch (err) { setError(errorMessage(err)); }
    finally { setLoadingLabels(false); }
  };

  return <section className="content carton-receiving">
    <PageTitle eyebrow="INWARD · CARTON VERIFICATION" title={`GRN-${String(grn.id).padStart(5, "0")}`}
      caption={`${grn.invoice_number} · ${grn.party_name || "Supplier not entered"} · ${grn.invoice_date || "Date not entered"}`}
      action={<button className="button secondary" onClick={() => navigate("/grn")}><ArrowLeft size={15}/> GRN history</button>}/>
    {error && <Notice error={error}/>}
    {notice && <div className="notice" role="status">{notice}</div>}
    <div className="metric-grid receiving-metrics">
      <article className="card metric"><div className="metric-label">Expected cartons</div><div className="metric-value">{grn.expected_cartons}</div><small>One carton per invoice product/batch line</small></article>
      <article className="card metric"><div className="metric-label">Verified / accounted for</div><div className="metric-value">{verified} / {grn.expected_cartons}</div><small>Missing cartons are recorded explicitly</small></article>
      <article className="card metric"><div className="metric-label">Shortage / excess cases</div><div className="metric-value">{varianceCount}</div><button className="button light" onClick={() => navigate(`/variance-reports?q=${encodeURIComponent(grn.invoice_number)}`)}>View variance report</button></article>
      <article className="card metric"><div className="metric-label">Receipt status</div><div className="metric-value receiving-status">{grn.status}</div><small>{isPosted ? "Actual stock posted" : "No stock added until receipt completion"}</small></article>
    </div>
    <progress className="receiving-progress" aria-label="Cartons accounted for" max={grn.expected_cartons || 1} value={verified}/>
    <div className="receiving-toolbar">
      <label className="table-search"><Search size={16}/><input aria-label="Search cartons" placeholder="Scan or search carton, product, batch" value={filter} onChange={event => setFilter(event.target.value)}/></label>
      <button className="button secondary" onClick={() => navigate("/printer-settings")}>Roll printer settings</button>
      <button className="button primary" disabled={!printables.length || loadingLabels || hasOpenEdits} onClick={() => void openPrint(printables)}><Printer size={15}/>{loadingLabels ? "Loading labels…" : `Print verified labels (${printables.length})`}</button>
    </div>
    <article className="card table-card"><div className="table-scroll"><table>
      <thead><tr><th>Carton / product</th><th>Batch / expiry</th><th>Invoice qty</th><th>Actual qty</th><th>Variance / section</th><th>Verification</th><th>Action</th></tr></thead>
      <tbody>{visible.map(carton => {
        const draft = draftFor(carton);
        const editable = !isPosted && (!carton.verified || editing[carton.id]);
        const expected = carton.expected_quantity ?? 0;
        const quantity = draft.present ? Number(draft.quantity) : 0;
        const valid = (!draft.present || draft.quantity.trim() !== "") && Number.isSafeInteger(quantity) && quantity >= 0;
        const delta = quantity - expected;
        const hasVariance = valid && delta !== 0;
        const pending = verify.isPending && verify.variables?.carton.id === carton.id;
        return <tr key={carton.id} data-carton={carton.carton_code}>
          <td><strong>{carton.carton_code}</strong><span className="carton-product">{carton.product}</span><small>{carton.product_code}</small></td>
          <td><span className="mono">{carton.batch}</span><small>{carton.expiry_date}</small></td>
          <td>{expected.toLocaleString("en-IN")}</td>
          <td>{editable ? <div className="quantity-verification">
            <input className="table-input quantity" type="number" min="0" step="1" aria-label={`Actual quantity ${carton.carton_code}`}
              value={draft.present ? draft.quantity : "0"} disabled={!draft.present || pending} placeholder="Count"
              onChange={event => updateDraft(carton, { quantity: event.target.value, acknowledged: false })}/>
            <label className="inline-checkbox"><input type="checkbox" checked={!draft.present}
              disabled={pending} onChange={event => updateDraft(carton, { present: !event.target.checked, quantity: event.target.checked ? "0" : "", acknowledged: false })}/>Carton missing</label>
          </div> : <strong>{carton.actual_quantity ?? "—"}</strong>}</td>
          <td><span className={`pill ${Number(carton.variance_quantity) !== 0 && carton.verified ? "warning" : ""}`}>
            {carton.verified ? `${Number(carton.variance_quantity) > 0 ? "+" : ""}${carton.variance_quantity ?? 0}` : "Not counted"}</span>
            <small>Section {carton.storage_section || "requires assignment"}</small>
            {editable && hasVariance && <div className="variance-ack">
              <span><AlertTriangle size={13}/> {Math.abs(delta)} {delta < 0 ? "short" : "extra"}</span>
              <input aria-label={`Variance reason ${carton.carton_code}`} placeholder="Reason / remarks" maxLength={500} disabled={pending} value={draft.reason} onChange={event => updateDraft(carton, { reason: event.target.value })}/>
              <label className="inline-checkbox"><input type="checkbox" checked={draft.acknowledged} disabled={pending} onChange={event => updateDraft(carton, { acknowledged: event.target.checked })}/>Accept actual count and record variance</label>
            </div>}
          </td>
          <td><span className={`pill ${carton.verification_status === "MATCHED" ? "" : "warning"}`}>{carton.verification_status || "PENDING"}</span>
            {carton.verified && <small>{carton.verified_by}{carton.verified_at ? ` · ${new Date(carton.verified_at).toLocaleString()}` : ""}</small>}</td>
          <td><div className="carton-actions">
            {editable ? <>
              <button className="button primary" disabled={verify.isPending || !valid || (hasVariance && (!draft.acknowledged || draft.reason.trim().length < 3))}
                onClick={() => verify.mutate({ carton, draft })}><Check size={14}/>{pending ? "Saving…" : "Verify quantity"}</button>
              {editing[carton.id] && <button className="button light" disabled={pending} onClick={() => { clearDraft(carton.id); setEditing(current => ({ ...current, [carton.id]: false })); }}>Cancel edit</button>}
            </> : <>
              {carton.printable && <button className="button light" disabled={loadingLabels || hasOpenEdits} onClick={() => void openPrint([carton])}><Printer size={14}/> Print QR</button>}
              {carton.verified && !carton.printable && <small>No received contents to label</small>}
              {!isPosted && <button className="button light" disabled={receive.isPending} onClick={() => { setDrafts(current => ({ ...current, [carton.id]: savedDraft(carton) })); setEditing(current => ({ ...current, [carton.id]: true })); }}>Edit verification</button>}
            </>}
          </div></td>
        </tr>;
      })}</tbody>
    </table></div>
      {!visible.length && <div className="empty">No matching cartons.</div>}
      <div className="post-row">
        <span>{isPosted ? "Receipt is read-only. Reprints retain the same carton identity." : hasOpenEdits ? "Save or cancel the open verification edits before completing this receipt." : "Verify each carton; shortages and excess quantities remain in the variance report. Inventory receives the actual quantity."}</span>
        {isPosted ? <button className="button primary" onClick={() => navigate("/storage")}>Open A–Z storage & putaway</button>
          : <button className="button primary" disabled={!canReceive || hasOpenEdits || receive.isPending || verify.isPending} onClick={() => receive.mutate()}>{receive.isPending ? "Posting…" : "Complete receipt & post stock"}</button>}
      </div>
    </article>
    <article className="card pad receiving-history" aria-label="GRN receiving and label history">
      <div className="receiving-history-heading">
        <div><h2>Receiving &amp; label history</h2><p>Recorded verification, posting and carton-label events for this GRN.</p></div>
      </div>
      {history.isLoading && <div className="empty">Loading receiving history…</div>}
      {history.isError && <Notice error="Receiving history could not be loaded from the backend."/>}
      {!history.isLoading && !history.isError && !history.data?.length && <div className="empty">No receiving history recorded.</div>}
      {!!history.data?.length && <ol className="receiving-history-list">
        {history.data.map(event => {
          const legacyLabelEvent = event.action === "legacy.carton_label_event";
          const legacyVarianceEvent = event.action.startsWith("legacy.variance.");
          const legacyType = typeof event.after.event_type === "string" ? event.after.event_type.replace(/_/g, " ").toLowerCase() : "previous event";
          const title = legacyLabelEvent ? `Legacy carton label · ${legacyType}`
            : legacyVarianceEvent ? `Legacy variance · ${event.action.slice("legacy.variance.".length).replace(/_/g, " ").toLowerCase()}`
            : event.action.replace(/[._]/g, " ");
          const details = typeof event.after.details === "string" ? event.after.details : "";
          return <li key={event.id}>
            <div className="receiving-history-event">
              <strong>{title}</strong>
              <span>{event.operator || "System"} · {new Date(event.created_at).toLocaleString()}</span>
              {details && <small>{details}</small>}
              {legacyLabelEvent && <small>Historical record only; it is not printer-service confirmation.</small>}
            </div>
          </li>;
        })}
      </ol>}
    </article>
    {jobs && <TrackedLabelPrintDialog jobs={jobs} onClose={() => setJobs(null)}/>}
  </section>;
}
