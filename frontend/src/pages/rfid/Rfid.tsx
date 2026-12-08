import { useEffect, useState } from "react";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Activity, Printer, Radio } from "lucide-react";
import { api, type Batch, type Product, type RfidTag } from "../../services/api";

import { PageTitle } from "../../components/common/PageTitle";
import { Notice } from "../../components/common/Notice";
import { errorMessage } from "../../utils/errorMessage";
import { TrackedLabelPrintDialog } from "../../components/printing/TrackedLabelPrintDialog";
import { loadTagLabel } from "../../services/labelData";
import type { PrintLabelJob } from "../../services/printer";

export function Rfid() {
  const client=useQueryClient();
  const products=useQuery({queryKey:["products"],queryFn:async()=> (await api.get<Product[]>("/products")).data});
  const [productId,setProductId]=useState("");
  const [batchId,setBatchId]=useState("");
  const [carton,setCarton]=useState("");
  const [message,setMessage]=useState("");
  const [scanMessage,setScanMessage]=useState("");
  const [printJobs,setPrintJobs]=useState<PrintLabelJob[]|null>(null);
  const [loadingLabel,setLoadingLabel]=useState(false);
  const productBatches=useQuery({queryKey:["batches",productId],queryFn:async()=> (await api.get<Batch[]>("/batches",{params:{product_id:productId}})).data,enabled:Boolean(productId)});
  const tags=useQuery({queryKey:["tags"],queryFn:async()=> (await api.get<RfidTag[]>("/rfid/tags")).data});
  const create=useMutation({mutationFn:async()=>api.post("/rfid/tags",{product_id:Number(productId),batch_id:Number(batchId),carton_code:carton}),onSuccess:async()=>{setMessage("Tag identity saved. Print the label and optionally write the EPC using an RFID roll.");await client.invalidateQueries({queryKey:["tags"]});},onError:e=>setMessage(errorMessage(e))});
  const simulateScan=async(epc:string)=>{
    try {
      const {data}=await api.post<{result:string;product?:string;batch?:string;location?:string}>("/rfid/scans/simulate",{epc});
      setScanMessage(data.result==="TAG_FOUND"?`SIMULATION · ${data.product} · batch ${data.batch} · ${data.location}`:"SIMULATION · Unknown EPC");
    } catch(e) { setScanMessage(errorMessage(e)); }
  };
  const printQr=async(tag:RfidTag)=>{
    setLoadingLabel(true);
    try { setPrintJobs([await loadTagLabel(tag.id)]); }
    catch(error) { setScanMessage(errorMessage(error)); }
    finally { setLoadingLabel(false); }
  };
  return <section className="content"><PageTitle eyebrow="CARTON TRACEABILITY" title="RFID & QR tag station" caption="Persist carton identities and send labels to the configured SITS-compatible roll printer. Reader scans below remain simulations."/>
    <div className="workflow-grid rfid-grid"><article className="card pad"><div className="card-heading"><div><div className="eyebrow">ENCODE CARTON</div><h2>Create a traceable tag</h2></div><Radio size={18} className="teal"/></div>
      {products.isError&&<Notice error="Product records could not be loaded from the backend."/>}
      <label className="block-label">Product<select value={productId} onChange={e=>{setProductId(e.target.value);setBatchId("");}}><option value="">Select product</option>{products.data?.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
      <label className="block-label">Batch<select value={batchId} onChange={e=>setBatchId(e.target.value)}><option value="">Select batch</option>{productBatches.data?.map(batch=><option key={batch.id} value={batch.id}>{batch.batch_number} · {batch.quantity} units · exp {batch.expiry_date}</option>)}</select></label>
      <label className="block-label">Carton reference<input value={carton} onChange={e=>setCarton(e.target.value)} placeholder="e.g. CARTON-0001"/></label>
      <button className="button primary wide" disabled={!productId||!batchId||create.isPending} onClick={()=>create.mutate()}>{create.isPending?"Saving…":"Create EPC & QR identity"}</button>
      <div className="sim-badge"><Activity size={15}/> RFID reader: SIMULATION MODE</div>{message&&<div className="notice">{message}</div>}
    </article><article className="card pad"><div className="card-heading"><div><div className="eyebrow">TAG REGISTER</div><h2>Generated carton labels</h2></div></div>
      {scanMessage&&<div className="notice">{scanMessage}</div>}
      {tags.isError&&<Notice error="Unable to load tag records from the backend."/>}
      {tags.data?.length?tags.data.map(tag=><div className="tag-entry" key={tag.id}><div className="tag-qr"><TagQrImage tag={tag}/></div><div className="tag-meta"><strong>{tag.product}</strong><span className="mono">{tag.epc}</span><small>Batch {tag.batch} · {tag.carton_code||"Carton not named"}</small><small className="simulation">SIMULATION · {tag.status}</small></div><button className="button light" onClick={()=>void simulateScan(tag.epc)}><Radio size={14}/> Scan</button><button className="button light" disabled={loadingLabel} onClick={()=>void printQr(tag)}><Printer size={14}/> Print</button></div>):<div className="empty">{tags.isLoading?"Loading tag records…":"No tags available from the connected backend."}</div>}
    </article></div>
    {printJobs&&<TrackedLabelPrintDialog jobs={printJobs} onClose={()=>setPrintJobs(null)}/>}
  </section>;
}

function TagQrImage({tag}:{tag:RfidTag}) {
  const query=useQuery({queryKey:["tag-qr",tag.id],queryFn:async()=> (await api.get<Blob>(`/rfid/tags/${tag.id}/qr`,{responseType:"blob"})).data});
  const [imageUrl,setImageUrl]=useState("");
  useEffect(()=>{
    if(!query.data)return;
    const url=URL.createObjectURL(query.data);
    setImageUrl(url);
    return ()=>URL.revokeObjectURL(url);
  },[query.data]);
  return imageUrl?<img src={imageUrl} alt={`QR ${tag.epc}`}/>:<span className="qr-unavailable">{query.isError?"QR unavailable":"Loading…"}</span>;
}
