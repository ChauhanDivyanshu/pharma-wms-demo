import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Activity, Printer, Radio } from "lucide-react";
import { api, type RfidTag, type WarehouseLocation } from "../../services/api";
import { PageTitle } from "../../components/common/PageTitle";
import { Notice } from "../../components/common/Notice";
import { errorMessage } from "../../utils/errorMessage";
import { TrackedLabelPrintDialog } from "../../components/printing/TrackedLabelPrintDialog";
import { loadTagLabel } from "../../services/labelData";
import type { PrintLabelJob } from "../../services/printer";

interface CartonStockItem {
  product_id:number; product:string; product_code:string; batch_id:number; batch:string;
  expiry_date:string; available_quantity:number;
  storage_letter:string|null;
}
interface SourceCarton {id:number;carton_code:string;location:WarehouseLocation;items:CartonStockItem[]}

export function Rfid() {
  const client = useQueryClient();
  const navigate = useNavigate();
  const cartons = useQuery({queryKey:["rfid-source-cartons"],queryFn:async()=> (await api.get<SourceCarton[]>("/rfid/source-cartons")).data});
  const tags = useQuery({queryKey:["tags"],queryFn:async()=> (await api.get<RfidTag[]>("/rfid/tags")).data});
  const [cartonId,setCartonId]=useState("");
  const [productId,setProductId]=useState("");
  const [batchId,setBatchId]=useState("");
  const [quantity,setQuantity]=useState("");
  const [message,setMessage]=useState("");
  const [scanMessage,setScanMessage]=useState("");
  const [printJobs,setPrintJobs]=useState<PrintLabelJob[]|null>(null);
  const [loadingLabel,setLoadingLabel]=useState(false);
  const [createdDestination,setCreatedDestination]=useState<{letter:string;floor:string}|null>(null);
  const carton=cartons.data?.find(item=>String(item.id)===cartonId);
  const cartonProducts=Array.from(new Map((carton?.items||[]).map(item=>[item.product_id,item])).values());
  const productItems=(carton?.items||[]).filter(item=>String(item.product_id)===productId);
  const selectedItem=productItems.find(item=>String(item.batch_id)===batchId);
  const itemTags=(tags.data||[]).filter(tag=>tag.tag_type==="LOOSE_ITEM");
  const create=useMutation({
    mutationFn:async()=>api.post<{tags:RfidTag[];carton_code:string;quantity:number;available_after:number;section_letter:string;floor_code:string}>("/rfid/tags/bulk",{
      carton_id:Number(cartonId),product_id:Number(productId),batch_id:Number(batchId),quantity:Number(quantity),
    }),
    onSuccess:async({data})=>{
      setCreatedDestination({letter:data.section_letter,floor:data.floor_code});
      setMessage(`${data.quantity} unique item labels created for carton ${data.carton_code}. Remaining in carton: ${data.available_after.toLocaleString("en-IN")} units.`);
      setQuantity("");
      await Promise.all([client.invalidateQueries({queryKey:["tags"]}),client.invalidateQueries({queryKey:["rfid-source-cartons"]}),
        client.invalidateQueries({queryKey:["batches"]}),client.invalidateQueries({queryKey:["products"]}),client.invalidateQueries({queryKey:["storage-overview"]}),
        client.invalidateQueries({queryKey:["section-balances"]}),client.invalidateQueries({queryKey:["location-movements"]})]);
      setLoadingLabel(true);
      try {setPrintJobs(await Promise.all(data.tags.map(tag=>loadTagLabel(tag.id))));}
      catch(error){setMessage(`Labels are saved and stock is updated, but print data could not be loaded: ${errorMessage(error)}`);}
      finally{setLoadingLabel(false);}
    },
    onError:error=>setMessage(errorMessage(error)),
  });
  const simulateScan=async(epc:string)=>{try{const {data}=await api.post<{result:string;product?:string;batch?:string;quantity?:number;location?:string}>("/rfid/scans/simulate",{epc});setScanMessage(data.result==="TAG_FOUND"?`${data.product} · Batch ${data.batch} · ${data.quantity} unit · ${data.location}`:"Unknown tag");}catch(error){setScanMessage(errorMessage(error));}};
  const printOne=async(tag:RfidTag)=>{setLoadingLabel(true);try{setPrintJobs([await loadTagLabel(tag.id)]);}catch(error){setScanMessage(errorMessage(error));}finally{setLoadingLabel(false);}};

  return <section className="content">
    <PageTitle eyebrow="LOOSE-ITEM STORAGE" title="RFID & QR tag station" caption="Choose the source carton and print one unique QR label for every loose packet moved to Ground Floor storage."/>
    <div className="workflow-grid rfid-grid">
      <article className="card pad">
        <div className="card-heading"><div><div className="eyebrow">TAG LOOSE ITEMS</div><h2>Create item labels</h2></div><Radio size={18} className="teal"/></div>
        {cartons.isError&&<Notice error="Stored Basement cartons could not be loaded."/>}
        <label className="block-label">1. Source carton<select value={cartonId} onChange={event=>{const next=cartons.data?.find(item=>String(item.id)===event.target.value);const first=next?.items.find(item=>item.available_quantity>0);setCartonId(event.target.value);setProductId(first?String(first.product_id):"");setBatchId(first?String(first.batch_id):"");setQuantity("");setCreatedDestination(null);}}><option value="">Select stored carton</option>{cartons.data?.map(item=><option key={item.id} value={item.id}>{item.carton_code} · {item.items.map(row=>row.product).join(", ")} · {item.location.display_path?.join(" / ")}</option>)}</select></label>
        <label className="block-label">2. Product<select value={productId} disabled={!carton} onChange={event=>{const first=carton?.items.find(item=>String(item.product_id)===event.target.value&&item.available_quantity>0);setProductId(event.target.value);setBatchId(first?String(first.batch_id):"");setQuantity("");}}><option value="">Select item in carton</option>{cartonProducts.map(item=><option key={item.product_id} value={item.product_id}>{item.product} ({item.product_code})</option>)}</select></label>
        <label className="block-label">3. Batch<select value={batchId} disabled={!productId} onChange={event=>{setBatchId(event.target.value);setQuantity("");}}><option value="">Select batch</option>{productItems.map(item=><option key={item.batch_id} value={item.batch_id}>{item.batch} · {item.available_quantity.toLocaleString("en-IN")} available · exp {item.expiry_date}</option>)}</select></label>
        <label className="block-label">4. Loose packets / labels<input type="number" min="1" max={selectedItem?.available_quantity||undefined} step="1" value={quantity} onChange={event=>setQuantity(event.target.value)} placeholder="For example: 12"/><small>{selectedItem?`${selectedItem.available_quantity.toLocaleString("en-IN")} packets available in this carton. Each packet gets its own unique QR.`:"Select a batch to see its available carton balance."}</small></label>
        <div className="notice">5. Putaway section: Ground Floor Section {selectedItem?.storage_letter||"—"}. The employee can place the printed packets in that section’s rack.</div>
        <p className="printer-hint">Selecting a carton fills its first available product and batch. Saving creates one unique QR per packet, subtracts the total from this carton, adds it to the matching Ground Floor section and records the movement.</p>
        <button className="button primary wide" disabled={!cartonId||!productId||!batchId||!Number.isInteger(Number(quantity))||Number(quantity)<=0||Number(quantity)>(selectedItem?.available_quantity||0)||create.isPending||loadingLabel} onClick={()=>{setMessage("");create.mutate();}}>{create.isPending?"Saving labels…":loadingLabel?"Preparing print jobs…":`Create & print ${Number(quantity)||0} QR labels`}</button>
        <div className="sim-badge"><Activity size={15}/> Reader status: simulation mode</div>
        {message&&<div className="notice" role="status">{message}{createdDestination&&<div className="notice-actions"><button className="button light" onClick={()=>navigate(`/storage/${createdDestination.letter}?floor=${encodeURIComponent(createdDestination.floor)}`)}>View Ground Floor Section {createdDestination.letter}</button></div>}</div>}
      </article>
      <article className="card pad">
        <div className="card-heading"><div><div className="eyebrow">ITEM TAGS</div><h2>Loose-item labels</h2></div></div>
        {scanMessage&&<div className="notice" role="status">{scanMessage}</div>}{tags.isError&&<Notice error="Unable to load tag records from the backend."/>}
        {itemTags.length?itemTags.map(tag=><div className="tag-entry" key={tag.id}><div className="tag-qr"><TagQrImage tag={tag}/></div><div className="tag-meta"><strong>{tag.product}</strong><span className="mono">{tag.epc}</span><small>Carton {tag.carton_code} · Batch {tag.batch} · 1 packet</small><small>{tag.location||tag.location_code}</small></div><button className="button light" onClick={()=>void simulateScan(tag.epc)}><Radio size={14}/> Scan</button><button className="button light" disabled={loadingLabel} onClick={()=>void printOne(tag)}><Printer size={14}/> Print</button></div>):<div className="empty">{tags.isLoading?"Loading item tags…":"No loose-item tags yet."}</div>}
      </article>
    </div>
    {printJobs&&<TrackedLabelPrintDialog jobs={printJobs} onClose={()=>setPrintJobs(null)}/>}
  </section>;
}

function TagQrImage({tag}:{tag:RfidTag}){
  const query=useQuery({queryKey:["tag-qr",tag.id],queryFn:async()=> (await api.get<Blob>(`/rfid/tags/${tag.id}/qr`,{responseType:"blob"})).data});
  const [imageUrl,setImageUrl]=useState("");
  useEffect(()=>{if(!query.data)return;const url=URL.createObjectURL(query.data);setImageUrl(url);return()=>URL.revokeObjectURL(url);},[query.data]);
  return imageUrl?<img src={imageUrl} alt={`QR ${tag.epc}`}/>:<span className="qr-unavailable">{query.isError?"QR unavailable":"Loading…"}</span>;
}
