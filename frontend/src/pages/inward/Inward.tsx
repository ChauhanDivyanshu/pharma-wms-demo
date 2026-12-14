import { useEffect, useRef, useState } from "react";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocation, useNavigate } from "react-router-dom";
import { FileScan, Printer, ShieldCheck } from "lucide-react";
import { api, type ExtractedInvoice, type GrnReceiving } from "../../services/api";

import type { View } from "../../types/navigation";
import { PageTitle } from "../../components/common/PageTitle";
import { Notice } from "../../components/common/Notice";
import { errorMessage } from "../../utils/errorMessage";
import { CartonReceiving } from "./CartonReceiving";
import { TrackedLabelPrintDialog } from "../../components/printing/TrackedLabelPrintDialog";
import { loadCartonLabel } from "../../services/labelData";
import type { PrintLabelJob } from "../../services/printer";
import "../../styles/receiving.css";

function alphabeticalSuggestion(name:string):string|null {
  const firstLetter=name.normalize("NFKD").match(/[A-Za-z]/)?.[0];
  return firstLetter?.toUpperCase()||null;
}

export function Inward({setView}:{setView:(view:View)=>void}) {
  const location=useLocation();
  const navigate=useNavigate();
  const queryClient=useQueryClient();
  const receivingId=Number(new URLSearchParams(location.search).get("grn"))||null;
  const [file,setFile]=useState<File|null>(null);
  const [invoice,setInvoice]=useState<ExtractedInvoice|null>(null);
  const [detectedCartonCount,setDetectedCartonCount]=useState<number|null>(null);
  const [message,setMessage]=useState("");
  const [cartonMode,setCartonMode]=useState<"LINE"|"MANUAL">("LINE");
  const [printJobs,setPrintJobs]=useState<PrintLabelJob[]|null>(null);
  const receiving=useQuery({
    queryKey:["grn-receiving",receivingId],
    queryFn:async()=> (await api.get<GrnReceiving>(`/grn/${receivingId}`)).data,
    enabled:Boolean(receivingId),
  });
  const extract=useMutation({mutationFn:async()=>{
    if(!file) throw new Error("Choose a PDF or image invoice.");
    const body=new FormData();body.append("file",file);
    return (await api.post<ExtractedInvoice>("/documents/extract",body,{headers:{"Content-Type":"multipart/form-data"}})).data;
  },onSuccess:(data)=>{setInvoice(data);setDetectedCartonCount(data.expected_cartons);setMessage("Document extracted. Review and correct every item and carton count.");},onError:(e)=>setMessage(errorMessage(e))});
  const post=useMutation({mutationFn:async()=>{
    if(!invoice)throw new Error("Extract an invoice first.");
    if(cartonMode==="MANUAL"&&(!invoice.expected_cartons||invoice.expected_cartons<1))throw new Error("Enter the invoice's expected carton count.");
    if(invoice.lines.some(line=>!line.product_name.trim()||!line.expiry_date||line.quantity<1))throw new Error("Every line needs a product, valid expiry date and quantity.");
    const {data}=await api.post<{id:number}>("/grn",{document_id:invoice.document_id,invoice_number:invoice.invoice_number||`MANUAL-${Date.now()}`,invoice_date:invoice.invoice_date,party_name:invoice.party_name,total_paise:invoice.grand_total_paise,carton_mode:cartonMode,expected_cartons:cartonMode==="LINE"?invoice.lines.length:invoice.expected_cartons,lines:invoice.lines});
    return data;
  },onSuccess:async(data)=>{await queryClient.invalidateQueries({queryKey:["grn"]});navigate(`/inward?grn=${data.id}`);},onError:(e)=>setMessage(errorMessage(e))});
  const scanCarton=useMutation({
    mutationFn:async(cartonCode:string)=>api.post(`/grn/${receivingId}/cartons/verify`,{carton_code:cartonCode.trim()}),
    onSuccess:async()=>{setMessage("Carton verified.");await queryClient.invalidateQueries({queryKey:["grn-receiving",receivingId]});await queryClient.invalidateQueries({queryKey:["grn"]});},
    onError:e=>setMessage(errorMessage(e)),
  });
  const verifyLine=useMutation({
    mutationFn:async(input:{id:number;quantity:number;acknowledged:boolean;reason:string})=>api.post(`/grn/${receivingId}/lines/${input.id}/verify`,{verified_quantity:input.quantity,acknowledge_variance:input.acknowledged,reason:input.reason.trim()}),
    onSuccess:async(_data,input)=>{
      await queryClient.invalidateQueries();
      setVerifiedQuantities(current=>{const next={...current};delete next[input.id];return next;});
      setManualEditing(current=>({...current,[input.id]:false}));
      setLineVariances(current=>{const next={...current};delete next[input.id];return next;});
      setMessage("Actual line quantity verified. Any shortage or excess is recorded in Variance & Reports.");
    },
    onError:e=>setMessage(errorMessage(e)),
  });
  const receive=useMutation({
    mutationFn:async()=>api.post(`/grn/${receivingId}/receive`),
    onSuccess:async()=>{setMessage("Receipt completed. Verified stock and ledger movements have been posted.");await queryClient.invalidateQueries();},
    onError:e=>setMessage(errorMessage(e)),
  });
  const [cartonCode,setCartonCode]=useState("");
  const [cartonCountDrafts,setCartonCountDrafts]=useState<Record<number,string>>({});
  const [verifiedQuantities,setVerifiedQuantities]=useState<Record<number,string>>({});
  const [manualEditing,setManualEditing]=useState<Record<number,boolean>>({});
  const [lineVariances,setLineVariances]=useState<Record<number,{reason:string;acknowledged:boolean}>>({});
  const [cartonContents,setCartonContents]=useState<Record<number,Record<number,string>>>({});
  const autoRepairAttempted=useRef(new Set<number>());
  const updateCartonCount=useMutation({
    mutationFn:async(input:{documentId:number;count:number})=>
      (await api.patch<{id:number;expected_cartons:number}>(`/grn/${input.documentId}/carton-count`,{expected_cartons:input.count})).data,
    onSuccess:async(data)=>{setMessage(`Expected carton count updated to ${data.expected_cartons}.`);setCartonCountDrafts(current=>({...current,[data.id]:String(data.expected_cartons)}));await queryClient.invalidateQueries({queryKey:["grn-receiving",data.id]});await queryClient.invalidateQueries({queryKey:["grn"]});},
    onError:error=>setMessage(errorMessage(error)),
  });
  const saveCartonContents=useMutation({
    mutationFn:async(input:{cartonId:number;items:{grn_line_id:number;quantity:number}[]})=>
      api.put(`/storage/cartons/${input.cartonId}/contents`,{items:input.items}),
    onSuccess:async(_data,input)=>{setCartonContents(current=>{const next={...current};delete next[input.cartonId];return next;});setMessage("Carton contents saved; mixed-section cartons are identified for mixed storage.");await queryClient.invalidateQueries({queryKey:["grn-receiving",receivingId]});},
    onError:error=>setMessage(errorMessage(error)),
  });
  const printCartonQr=async(carton:{id:number;carton_code:string})=>{
    try { setPrintJobs([await loadCartonLabel(carton.id)]); }
    catch(error) { setMessage(errorMessage(error)); }
  };
  const printVerifiedLineQr=useMutation({
    mutationFn:async(lineId:number)=>{
      const {data}=await api.post<GrnReceiving>(`/grn/${receivingId}/repair-cartons`);
      const carton=data.cartons.find(item=>item.grn_line_id===lineId);
      if(!carton)throw new Error("No saved carton is linked to this invoice line.");
      if(!carton.printable)throw new Error("A QR label is available after this line has a positive verified quantity.");
      return loadCartonLabel(carton.id);
    },
    onSuccess:job=>setPrintJobs([job]),
    onError:error=>setMessage(errorMessage(error)),
  });
  const repairCartons=useMutation({
    mutationFn:async()=>api.post(`/grn/${receivingId}/repair-cartons`),
    onSuccess:async()=>{setMessage("Expected line-carton mapping created.");await queryClient.invalidateQueries();},
    onError:error=>setMessage(errorMessage(error)),
  });

  const grn=receiving.data;
  const reviewDraft=grn?.status==="REVIEW"?grn.review_fields:null;
  const canRepairManualCartons=Boolean(grn&&grn.status==="RECEIVING"&&grn.carton_mode==="MANUAL"&&grn.lines.length>0&&!grn.cartons.length);
  const needsLineCartonRepair=Boolean(canRepairManualCartons&&grn&&grn.expected_cartons<grn.lines.length);
  useEffect(()=>{
    if(!reviewDraft||invoice)return;
    setInvoice(reviewDraft);
    setDetectedCartonCount(reviewDraft.expected_cartons);
    setMessage("Saved invoice review restored. Check the extracted fields, then save the GRN to continue carton verification.");
  },[reviewDraft,invoice]);
  useEffect(()=>{
    if(!grn||!needsLineCartonRepair||repairCartons.isPending||autoRepairAttempted.current.has(grn.id))return;
    autoRepairAttempted.current.add(grn.id);
    repairCartons.mutate();
  },[grn?.id,needsLineCartonRepair,repairCartons.isPending,repairCartons.mutate]);

  if(receivingId&&grn?.status!=="REVIEW") {
    if(grn?.carton_mode==="LINE")return <CartonReceiving key={grn.id} grn={grn}/>;
    const cartonAllocations=new Map<number,number>();
    for(const carton of grn?.cartons||[])for(const item of carton.items)cartonAllocations.set(item.grn_line_id,(cartonAllocations.get(item.grn_line_id)||0)+item.quantity);
    const cartonsWithContents=grn?.cartons.filter(carton=>carton.items.length>0).length||0;
    const contentsMatch=Boolean(grn&&grn.lines.every(line=>line.verified&&(cartonAllocations.get(line.id)??0)===line.verified_quantity));
    const hasUnsavedManualEdits=Boolean(grn&&(grn.lines.some(line=>manualEditing[line.id]||verifiedQuantities[line.id]!==undefined)||grn.cartons.some(carton=>cartonContents[carton.id]!==undefined)));
    const canReceive=Boolean(grn&&grn.status==="RECEIVING"&&grn.verified_cartons===grn.expected_cartons&&grn.cartons.length===grn.expected_cartons&&grn.lines.length>0&&contentsMatch&&cartonsWithContents===grn.expected_cartons&&!hasUnsavedManualEdits&&!verifyLine.isPending&&!saveCartonContents.isPending);
    return <section className="content"><PageTitle eyebrow="INWARD · PHYSICAL VERIFICATION" title="Verify received cartons" caption="Compare every physical carton and invoice line before any stock is added to inventory." action={<button className="button secondary" onClick={()=>setView("grn")}>GRN history</button>}/>
      {receiving.isError&&<Notice error={`Unable to load this GRN. ${errorMessage(receiving.error)}`}/>}
      {grn?.status==="RECEIVING"&&grn.carton_mode==="MANUAL"&&<div className="receiving-repair"><p>{needsLineCartonRepair?repairCartons.isPending?`Creating one separate carton for each of the ${grn.lines.length} invoice lines…`:`This receipt has ${grn.lines.length} invoice lines but only ${grn.expected_cartons} expected carton. It will be corrected to one carton per product/batch line.`:canRepairManualCartons?"This receipt uses manual mapping. Convert it to one separate carton per invoice line if the physical delivery matches.":"This receipt has scanned or verified carton data, so its existing manual mapping is protected."}</p>{canRepairManualCartons&&<button className="button secondary" disabled={repairCartons.isPending||needsLineCartonRepair&&!repairCartons.isError} onClick={()=>repairCartons.mutate()}>{repairCartons.isPending?"Creating cartons…":needsLineCartonRepair?"Retry carton correction":"Use one carton per invoice line"}</button>}</div>}
      {grn&&<><article className="card pad receiving-summary"><div><div className="eyebrow">GRN-{String(grn.id).padStart(5,"0")}</div><h2>{grn.invoice_number}</h2><p>{grn.party_name||"Supplier not identified"} · {grn.invoice_date||"Date not identified"}</p></div><div className="receiving-count"><strong>{grn.verified_cartons} / {grn.expected_cartons}</strong><span>cartons verified</span></div><span className={grn.status==="POSTED"?"pill":"pill warning"}>{grn.status}</span>
        {grn.status==="RECEIVING"&&<form className="carton-count-correction" onSubmit={event=>{event.preventDefault();const count=Number(cartonCountDrafts[grn.id]??grn.expected_cartons);if(Number.isSafeInteger(count)&&count>=1)updateCartonCount.mutate({documentId:grn.id,count});}}>
          <label>Actual cartons expected<input type="number" min={Math.max(1,grn.verified_cartons)} step="1" value={cartonCountDrafts[grn.id]??String(grn.expected_cartons)} onChange={event=>setCartonCountDrafts({...cartonCountDrafts,[grn.id]:event.target.value})}/></label>
          <button className="button secondary" disabled={updateCartonCount.isPending||!Number.isSafeInteger(Number(cartonCountDrafts[grn.id]??grn.expected_cartons))||Number(cartonCountDrafts[grn.id]??grn.expected_cartons)<1||Number(cartonCountDrafts[grn.id]??grn.expected_cartons)===grn.expected_cartons}>{updateCartonCount.isPending?"Updating…":"Update carton count"}</button>
          <small>Use the physical delivery count. Product-line count and unit quantity do not determine carton count; scanned cartons cannot be removed.</small>
        </form>}
      </article>
        {grn.status==="RECEIVING"&&<article className="card pad receiving-card"><div className="section-title"><span className="step">01</span><div><h2>Verify each carton</h2><p>Scan a barcode or type the unique carton reference shown on its label.</p></div></div><form className="carton-scan-form" onSubmit={event=>{event.preventDefault();if(cartonCode.trim()){scanCarton.mutate(cartonCode);setCartonCode("");}}}><input aria-label="Carton code" autoComplete="off" placeholder="Scan or enter carton code" value={cartonCode} onChange={event=>setCartonCode(event.target.value)} required/><button className="button primary" disabled={!cartonCode.trim()||scanCarton.isPending||grn.verified_cartons>=grn.expected_cartons}>{scanCarton.isPending?"Verifying…":"Verify carton"}</button></form>
          {grn.cartons.length>0&&<div className="carton-register">{grn.cartons.map((carton,index)=><article className="carton-register-item" key={carton.id}>
            <div className="carton-register-heading"><span className="verified-carton"><ShieldCheck size={14}/><strong>{carton.carton_code}</strong><small>Carton {index+1} · {carton.status} · {carton.mixed?"MIXED":"Single section"}</small></span><button type="button" className="button light" disabled={!carton.printable||hasUnsavedManualEdits||verifyLine.isPending||saveCartonContents.isPending} title={carton.printable?"Print the verified carton label":"Verify line quantities and save carton contents first"} onClick={()=>void printCartonQr(carton)}><Printer size={14}/> Print QR</button></div>
            <details><summary>Assign actual carton contents</summary><p>Enter only quantities physically verified in this carton. More than one medicine section will mark it mixed.</p>
              <div className="carton-content-grid">{grn.lines.map(line=><label key={line.id}>{line.product} · {line.batch}<input type="number" min="0" step="1" value={cartonContents[carton.id]?.[line.id]??String(carton.items.find(item=>item.grn_line_id===line.id)?.quantity||"")} onChange={event=>{const current=cartonContents[carton.id]||Object.fromEntries(carton.items.map(item=>[item.grn_line_id,String(item.quantity)]));setCartonContents({...cartonContents,[carton.id]:{...current,[line.id]:event.target.value}});}}/></label>)}</div>
              <button type="button" className="button secondary" disabled={saveCartonContents.isPending||!cartonContents[carton.id]} onClick={()=>{
                const items=Object.entries(cartonContents[carton.id]||{}).filter(([,quantity])=>Number(quantity)>0).map(([lineId,quantity])=>({grn_line_id:Number(lineId),quantity:Number(quantity)}));
                saveCartonContents.mutate({cartonId:carton.id,items});
              }}>{saveCartonContents.isPending?"Saving…":"Save carton contents"}</button>
            </details>
          </article>)}</div>}
        </article>}
        <article className="card table-card receiving-lines"><div className="receiving-table-heading"><div><div className="eyebrow">INVOICE LINE ITEMS</div><h2>Physical quantity check</h2></div><div className="receiving-checks"><span>{grn.lines.filter(line=>line.verified).length} / {grn.lines.length} lines verified</span><span>{cartonsWithContents} / {grn.expected_cartons} cartons with contents saved</span></div></div>
          <div className="table-scroll"><table><thead><tr><th>Product</th><th>Batch</th><th>Expiry</th><th>Invoice qty</th><th>Counted qty</th><th>Verification</th><th>Action</th></tr></thead><tbody>{grn.lines.map(line=>{
            const editable=grn.status==="RECEIVING"&&(!line.verified||manualEditing[line.id]);
            const draft=verifiedQuantities[line.id]??String(line.verified_quantity??"");
            const quantity=Number(draft);
            const valid=draft.trim()!==""&&Number.isSafeInteger(quantity)&&quantity>=0;
            const difference=quantity-line.expected_quantity;
            const hasVariance=valid&&difference!==0;
            const variance=lineVariances[line.id]??{reason:"",acknowledged:false};
            const savedDifference=(line.verified_quantity??line.expected_quantity)-line.expected_quantity;
            const status=!line.verified?"PENDING":savedDifference<0?`SHORTAGE · ${-savedDifference}`:savedDifference>0?`EXCESS · ${savedDifference}`:"MATCHED";
            return <tr key={line.id}>
              <td><strong>{line.product}</strong></td><td className="mono">{line.batch}</td><td>{line.expiry_date}</td><td>{line.expected_quantity.toLocaleString("en-IN")}</td>
              <td>{editable?<div className="quantity-verification">
                <input aria-label={`Counted quantity for ${line.product}`} className="table-input quantity" type="number" min="0" step="1" value={draft} disabled={verifyLine.isPending} onChange={event=>{setVerifiedQuantities(current=>({...current,[line.id]:event.target.value}));setLineVariances(current=>({...current,[line.id]:{...variance,acknowledged:false}}));}}/>
                {hasVariance&&<div className="variance-confirmation"><strong>{difference<0?`${-difference} units short`:`${difference} extra units`}</strong>
                  <input aria-label={`Variance reason for ${line.product}`} placeholder="Reason for quantity difference" maxLength={500} value={variance.reason} onChange={event=>setLineVariances(current=>({...current,[line.id]:{...variance,reason:event.target.value}}))}/>
                  <label><input type="checkbox" checked={variance.acknowledged} onChange={event=>setLineVariances(current=>({...current,[line.id]:{...variance,acknowledged:event.target.checked}}))}/> I acknowledge this variance</label>
                </div>}
              </div>:line.verified_quantity}</td>
              <td><span className={line.verified&&savedDifference===0?"pill":"pill warning"}>{status}</span></td>
              <td>{grn.status==="RECEIVING"&&(editable?<div className="carton-action-group">
                <button className="button light" disabled={verifyLine.isPending||!valid||(hasVariance&&(!variance.acknowledged||variance.reason.trim().length<3))} onClick={()=>verifyLine.mutate({id:line.id,quantity,reason:variance.reason,acknowledged:variance.acknowledged})}>Verify quantity</button>
                {line.verified&&<button className="button light" disabled={verifyLine.isPending} onClick={()=>{setManualEditing(current=>({...current,[line.id]:false}));setVerifiedQuantities(current=>{const next={...current};delete next[line.id];return next;});setLineVariances(current=>{const next={...current};delete next[line.id];return next;});}}>Cancel edit</button>}
              </div>:<div className="carton-action-group">
                <button className="button light" onClick={()=>{setVerifiedQuantities(current=>({...current,[line.id]:String(line.verified_quantity??"")}));setLineVariances(current=>({...current,[line.id]:{reason:"",acknowledged:false}}));setManualEditing(current=>({...current,[line.id]:true}));}}>Edit verification</button>
                {line.verified&&(line.verified_quantity??0)>0&&grn.cartons.length===0&&<button className="button light" disabled={printVerifiedLineQr.isPending||repairCartons.isPending||needsLineCartonRepair&&!repairCartons.isError} onClick={()=>printVerifiedLineQr.mutate(line.id)}><Printer size={14}/>{printVerifiedLineQr.isPending?"Preparing QR…":"Print QR"}</button>}
              </div>)}</td>
            </tr>;
          })}</tbody></table></div>
          {!grn.lines.length&&<div className="empty">This GRN has no saved product lines.</div>}
          {grn.status==="RECEIVING"&&<div className="post-row"><span>Inventory stays unchanged until every carton is scanned and allocated contents equal the actual verified line quantities. Save or cancel any open edits before completing the receipt.</span><button className="button primary" disabled={!canReceive||receive.isPending} onClick={()=>receive.mutate()}>{receive.isPending?"Posting stock…":"Complete receipt & post stock"}</button></div>}
        </article>
      </>}
      {message&&<div className={message.startsWith("Request")||message.startsWith("Unable")?"notice error":"notice"}>{message}</div>}
      {printJobs&&<TrackedLabelPrintDialog jobs={printJobs} onClose={()=>{setPrintJobs(null);void queryClient.invalidateQueries({queryKey:["grn-receiving",receivingId]});}}/>}
    </section>;
  }
  return <section className="content"><PageTitle eyebrow="INWARD · DOCUMENT REVIEW" title="Invoice OCR & GRN" caption="Extract from searchable PDF, correct the fields, and explicitly post verified stock."/>
    <div className="notice">Review the invoice. Default: one carton per product/batch line. Actual receiving quantities are verified separately and stock is posted only on completion.</div>
    <div className="workflow-grid"><article className="card pad"><div className="section-title"><span className="step">01</span><div><h2>Upload source invoice</h2><p>Local PDF/image OCR · maximum 20 MB</p></div></div>
      <label className="drop-area"><FileScan size={26}/><strong>{file?.name||"Choose a PDF or invoice image"}</strong><span>PDF, JPEG or PNG · nothing is posted automatically</span><input type="file" accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg" onChange={e=>setFile(e.target.files?.[0]||null)}/></label>
      <button className="button primary wide" disabled={!file||extract.isPending} onClick={()=>extract.mutate()}>{extract.isPending?"Extracting…":"Extract invoice fields"}</button>
      {message&&<div className={message.startsWith("Unable")||message.startsWith("Request")||message.startsWith("Could")?"notice error":"notice"}>{message}</div>}
    </article>
    <article className="card pad"><div className="section-title"><span className="step">02</span><div><h2>Review extracted fields</h2><p>Human verification required before stock posting</p></div></div>
      <label className="carton-mode-options">Carton mapping<select value={cartonMode} onChange={event=>setCartonMode(event.target.value as "LINE"|"MANUAL")}><option value="LINE">One product/batch line per carton (default)</option><option value="MANUAL">Manual split / mixed cartons</option></select></label>
      {!invoice?<div className="empty">Upload a PDF to see extracted fields here.</div>:<>
        <div className="field-grid"><label>Invoice number<input value={invoice.invoice_number} onChange={e=>setInvoice({...invoice,invoice_number:e.target.value})}/></label><label>Invoice date<input value={invoice.invoice_date} onChange={e=>setInvoice({...invoice,invoice_date:e.target.value})}/></label><label className="span">Supplier / party<input value={invoice.party_name} onChange={e=>setInvoice({...invoice,party_name:e.target.value})}/></label><label>Expected cartons<input type="number" min="1" disabled={cartonMode==="LINE"} value={cartonMode==="LINE"?invoice.lines.length:(invoice.expected_cartons??"")} onChange={e=>setInvoice({...invoice,expected_cartons:e.target.value?Number(e.target.value):null})}/><small className="field-hint">{cartonMode==="LINE"?invoice.expected_cartons&&invoice.expected_cartons!==invoice.lines.length?`${invoice.lines.length} product/batch lines will create ${invoice.lines.length} cartons. OCR found ${invoice.expected_cartons} cases; if those are the physical cartons, choose Manual split / mixed cartons and confirm the count.`:`${invoice.lines.length} product/batch lines create ${invoice.lines.length} cartons.`:detectedCartonCount===null?"Enter the physical carton count for manual split/mixed mapping.":`OCR case count: ${detectedCartonCount}. Confirm against the delivery.`}</small></label></div>
        <div className="table-scroll"><table><thead><tr><th>Product</th><th>HSN</th><th>Batch</th><th>Pack</th><th>Manufacturer</th><th>Mfg date</th><th>Expiry</th><th>MRP ₹</th><th>Qty</th><th>OCR</th><th></th></tr></thead><tbody>{invoice.lines.map((line,i)=><tr key={`${line.product_name}-${i}`}><td><input className="table-input" value={line.product_name} aria-label={`Product line ${i+1}`} onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,product_name:e.target.value}:item)})}/></td><td><input className="table-input small-field" value={line.hsn} aria-label="HSN" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,hsn:e.target.value}:item)})}/></td><td><input className="table-input mono" value={line.batch} aria-label="Batch" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,batch:e.target.value}:item)})}/></td><td><input className="table-input" value={line.pack} aria-label="Pack size" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,pack:e.target.value}:item)})}/></td><td><input className="table-input" value={line.manufacturer} aria-label="Manufacturer" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,manufacturer:e.target.value}:item)})}/></td><td><input className="table-input" type="date" value={line.manufacturing_date??""} aria-label="Manufacturing date" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,manufacturing_date:e.target.value||null}:item)})}/></td><td><input className="table-input" type="date" value={line.expiry_date} aria-label="Expiry date" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,expiry_date:e.target.value}:item)})}/></td><td><input className="table-input quantity" type="number" min="0" step="0.01" value={(line.mrp_paise/100).toFixed(2)} aria-label="MRP in rupees" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,mrp_paise:Math.round(Number(e.target.value)*100)}:item)})}/></td><td><input className="table-input quantity" type="number" min="1" value={line.quantity} aria-label="Invoice quantity" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,quantity:Number(e.target.value)}:item)})}/></td><td>{Math.round(line.confidence*100)}%</td><td><button className="button light line-remove" aria-label={`Remove product line ${i+1}`} onClick={()=>setInvoice({...invoice,lines:invoice.lines.filter((_,j)=>j!==i)})}>×</button></td></tr>)}</tbody></table></div>
        <div className="notice">Alphabetical section suggestions: {invoice.lines.map((line,index)=>`${line.product_name||`Line ${index+1}`} → ${alphabeticalSuggestion(line.product_name)||"administrator assignment required"}`).join(" · ")}</div>
        <button className="button secondary receiving-add-line" onClick={()=>setInvoice({...invoice,lines:[...invoice.lines,{product_name:"",hsn:"",batch:"",quantity:1,pack:"",mrp_paise:0,manufacturing_date:null,expiry_date:"2028-06-30",manufacturer:"",confidence:0}]})}>+ Add manual product line</button>
        <div className="post-row"><span>Invoice total: <strong>₹{(invoice.grand_total_paise/100).toLocaleString("en-IN",{minimumFractionDigits:2})}</strong></span><button className="button primary" disabled={!invoice.lines.length||(cartonMode==="MANUAL"&&!invoice.expected_cartons)||post.isPending} onClick={()=>{setMessage("");post.mutate();}}>{post.isPending?"Saving GRN…":"Save GRN & verify cartons"}</button></div>
      </>}
    </article></div>
  </section>;
}
