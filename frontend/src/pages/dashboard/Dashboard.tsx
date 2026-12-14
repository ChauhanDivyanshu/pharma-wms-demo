import { useQuery } from "@tanstack/react-query";

import { Activity, Boxes, Package, Radio, ShieldCheck, Upload, Warehouse } from "lucide-react";
import { api, type DashboardSummary } from "../../services/api";

import type { View } from "../../types/navigation";
import { PageTitle } from "../../components/common/PageTitle";
import { Notice } from "../../components/common/Notice";

export function Dashboard({setView,canAccessView,connectionMessage}:{setView:(view:View)=>void;canAccessView:(view:View)=>boolean;connectionMessage:string}) {
  const query = useQuery({queryKey:["dashboard"],queryFn:async()=> (await api.get<DashboardSummary>("/dashboard/summary")).data});
  const summary=query.data;
  const metrics=[
    ["Products",summary?.products,Package,"inventory"],
    ["Warehouses",summary?.warehouses,Warehouse,"master"],
    ["Batch records",summary?.batches,Boxes,"batches"],
    ["Physical stock units",summary?.physical_stock,Activity,"batches"],
  ] as const;
  return <section className="content"><PageTitle eyebrow="OPERATIONS OVERVIEW" title="Warehouse dashboard" caption="Live totals from the configured WMS backend." action={canAccessView("inward")?<button className="button primary" onClick={()=>setView("inward")}><Upload size={16}/> Receive stock</button>:undefined}/>
    {query.isError&&<Notice error={`Live dashboard data is unavailable. ${connectionMessage} No sample totals are displayed.`}/>}
    <div className="metric-grid">{metrics.map(([label,value,Icon,target])=>canAccessView(target)?<button className="metric card metric-button" key={label} onClick={()=>setView(target)} aria-label={`Open ${label}`}><div className="metric-icon"><Icon size={18}/></div><div className="metric-label">{label}</div><div className="metric-value">{query.isLoading?"…":query.isError?"—":Number(value??0).toLocaleString("en-IN")}</div><div className="metric-foot">{query.isError?"No live data":"Open live records →"}</div></button>:<article className="metric card" key={label} aria-label={`${label}; access not granted`}><div className="metric-icon"><Icon size={18}/></div><div className="metric-label">{label}</div><div className="metric-value">{query.isLoading?"…":query.isError?"—":Number(value??0).toLocaleString("en-IN")}</div><div className="metric-foot">{query.isError?"No live data":"Permission required to open"}</div></article>)}</div>
    <div className="dashboard-grid">{canAccessView("inward")&&<article className="card section-card"><div className="card-heading"><div><div className="eyebrow">INWARD PROCESS</div><h2>Invoice capture & stock receipt</h2></div><ShieldCheck size={18} className="teal"/></div><p>Review invoice lines, verify every physical carton and item quantity, then explicitly complete the GRN. Stock is not posted early.</p><button className="button secondary" onClick={()=>setView("inward")}>Open invoice review <span>→</span></button></article>}
    {canAccessView("rfid")&&<article className="card section-card"><div className="card-heading"><div><div className="eyebrow">TRACEABILITY</div><h2>RFID / QR label station</h2></div><Radio size={18} className="teal"/></div><p>Generate EPCs and QR labels for cartons. Reader events are simulated and clearly identified.</p><button className="button secondary" onClick={()=>setView("rfid")}>Open tag station <span>→</span></button></article>}</div>
    <article className="card section-card dashboard-pending"><div className="eyebrow">ADDITIONAL LIVE METRICS</div><h2>Operational queues</h2><p>The dashboard API exposes master-data and physical-stock totals. Use the batch, GRN, sales-order and ledger screens for their live detail records; the dashboard does not invent roll-up metrics.</p><div className="pending-metric-list"><span>Low-stock alerts · API pending</span><span>Expiry details · see Batches & stock</span><span>Purchase queue · API pending</span><span>Recent transactions · see Stock ledger</span></div></article>
    <div className="card bottom-note"><Activity size={17}/><span><strong>Backend-managed data</strong> · The desktop client does not create a local database or run the backend. RFID scans are simulation-only.</span></div>
  </section>;
}
