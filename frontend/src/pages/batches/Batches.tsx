import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Activity, Search } from "lucide-react";
import { api, type Batch } from "../../services/api";

import { PageTitle } from "../../components/common/PageTitle";
import { Notice } from "../../components/common/Notice";
import { errorMessage } from "../../utils/errorMessage";

export function Batches() {
  const navigate=useNavigate();
  const client=useQueryClient();
  const query=useQuery({queryKey:["batches"],queryFn:async()=> (await api.get<Batch[]>("/batches")).data});
  const [filter,setFilter]=useState("");
  const [status,setStatus]=useState("ALL");
  const [message,setMessage]=useState("");
  const [deleteError,setDeleteError]=useState(false);
  const deleteBatch=useMutation({mutationFn:async(id:number)=>api.delete(`/batches/${id}`),onSuccess:async()=>{setDeleteError(false);setMessage("Unused batch deleted.");await client.invalidateQueries({queryKey:["batches"]});await client.invalidateQueries({queryKey:["products"]});await client.invalidateQueries({queryKey:["storage-overview"]});},onError:error=>{setDeleteError(true);setMessage(errorMessage(error));}});
  const today=new Date();
  today.setHours(0,0,0,0);
  const rows=(query.data||[]).map(batch=>{
    const expiry=new Date(`${batch.expiry_date}T00:00:00`);
    const days=Math.ceil((expiry.getTime()-today.getTime())/86_400_000);
    const expiryStatus=days<0?"EXPIRED":days<=90?"EXPIRING SOON":"IN DATE";
    return {...batch,expiryStatus};
  }).filter(batch=>{
    const matchesText=`${batch.product} ${batch.batch_number} ${batch.location}`.toLowerCase().includes(filter.trim().toLowerCase());
    const matchesStatus=status==="ALL"||batch.quality_status===status||batch.expiryStatus===status;
    return matchesText&&matchesStatus;
  });
  return <section className="content"><PageTitle eyebrow="INVENTORY TRACEABILITY" title="Batches & stock" caption="Live batch balances, locations, quality and expiry dates from the connected API."/>
    <article className="card table-card">{query.isError&&<Notice error="Batch balances could not be loaded from the backend."/>}
      {message&&<div className={deleteError?"notice error":"notice"} role={deleteError?"alert":"status"}>{message}{deleteError&&<p>On-hand stock or transaction history keeps this batch. For test cleanup, a Super Admin can open GRN history and delete its source invoice when the receipt stock is still untouched.</p>}</div>}
      <div className="table-toolbar"><label className="table-search"><Search size={15}/><input aria-label="Search batches" placeholder="Search products, batches, locations…" value={filter} onChange={event=>setFilter(event.target.value)}/></label>
        <select aria-label="Filter batches by status" value={status} onChange={event=>setStatus(event.target.value)}><option value="ALL">All status</option>{["RELEASED","QUARANTINED","BLOCKED","DAMAGED","EXPIRING SOON","EXPIRED"].map(item=><option key={item}>{item}</option>)}</select>
        <span>{query.isError?"No live data":query.isLoading?"Loading…":`${rows.length} batches`}</span>
      </div>
      <div className="table-scroll"><table><thead><tr><th>Product / batch</th><th>Manufactured</th><th>Expiry</th><th>On hand</th><th>Location</th><th>Quality</th><th>Expiry status</th><th>Actions</th></tr></thead><tbody>{rows.map(batch=><tr key={batch.id}><td><strong>{batch.product}</strong><small className="mono">{batch.batch_number}</small></td><td>{batch.manufacturing_date||"—"}</td><td>{batch.expiry_date}</td><td>{batch.quantity.toLocaleString("en-IN")}</td><td>{batch.location||"—"}</td><td><span className="pill">{batch.quality_status}</span></td><td><span className={batch.expiryStatus==="EXPIRED"?"pill danger":batch.expiryStatus==="EXPIRING SOON"?"pill warning":"pill"}>{batch.expiryStatus}</span></td><td>{batch.quantity>0?<button className="button light" onClick={()=>navigate("/grn")}>Delete source invoice</button>:<button className="button destructive" disabled={deleteBatch.isPending} onClick={()=>{if(window.confirm(`Permanently delete batch ${batch.batch_number}? Deletion is allowed only when it has zero stock and no transaction history.`)){setDeleteError(false);deleteBatch.mutate(batch.id);}}}>Delete</button>}</td></tr>)}</tbody></table></div>
      {query.isLoading&&<div className="empty">Loading batch balances…</div>}
      {query.isError&&<div className="empty">No live batch data is available.</div>}
      {query.data&&!rows.length&&<div className="empty">No batches match this filter.</div>}
      {query.data?.length ? <div className="bottom-note"><Activity size={17}/><span>Quantities shown are physical on-hand balances. The current API does not expose reservation or available-to-promise balances.</span></div> : null}
    </article>
  </section>;
}
