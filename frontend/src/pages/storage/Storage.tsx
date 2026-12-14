import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Search } from "lucide-react";
import { api, type WarehouseLocation } from "../../services/api";

import { PageTitle } from "../../components/common/PageTitle";
import { Notice } from "../../components/common/Notice";
import { errorMessage } from "../../utils/errorMessage";

type StorageSectionSummary = {
  letter:string;products:number;cartons:number;available_stock:number;occupied_locations:number;
  empty_locations:number;low_stock_alerts:number;near_expiry_items:number;pending_putaway:number;locations:number;
};
type StorageFloor = {code:string;name:string;display_name:string};
type PutawayTaskRow = {
  id:number;document_id:number;batch_id:number;product:string;product_code:string;batch:string;
  expiry_date:string;quantity:number;suggested_section:string|null;
  suggested_location:WarehouseLocation|null;destination_location:WarehouseLocation|null;status:string;
};
type StorageCartonRow = {
  id:number;carton_code:string;grn_id:number;invoice_number:string;status:string;mixed:boolean;
  location:WarehouseLocation|null;items:{product:string;product_code:string;batch:string;expiry_date:string;quantity:number;section:string|null}[];
};
type StorageSearchResult = {
  type:string;product?:string;product_code?:string;batch?:string;expiry_date?:string;quantity?:number;
  section?:string|null;carton_code?:string;code?:string;name?:string;path?:string[];locations?:WarehouseLocation[];
};

export function Storage() {
  const client=useQueryClient();
  const navigate = useNavigate();
  const [searchParams,setSearchParams]=useSearchParams();
  const [searchText,setSearchText]=useState("");
  const floorCode=searchParams.get("floor")||"WH01-BSMT";
  const [manualLocation,setManualLocation]=useState<Record<number,string>>({});
  const [scannedCode,setScannedCode]=useState<Record<number,string>>({});
  const [overrideReason,setOverrideReason]=useState<Record<number,string>>({});
  const [cartonDestination,setCartonDestination]=useState<Record<number,string>>({});
  const [cartonOverride,setCartonOverride]=useState<Record<number,string>>({});
  const [cartonMoveReason,setCartonMoveReason]=useState<Record<number,string>>({});
  const [message,setMessage]=useState("");
  const floors=useQuery({queryKey:["storage-floors"],queryFn:async()=> (await api.get<StorageFloor[]>("/storage/floors")).data});
  useEffect(()=>{if(floors.data?.length&&!floors.data.some(floor=>floor.code===floorCode))setSearchParams({floor:floors.data[0].code},{replace:true});},[floors.data,floorCode,setSearchParams]);
  const overview=useQuery({queryKey:["storage-overview",floorCode],queryFn:async()=> (await api.get<StorageSectionSummary[]>("/storage/overview",{params:{floor_code:floorCode}})).data});
  const tasks=useQuery({queryKey:["putaway"],queryFn:async()=> (await api.get<PutawayTaskRow[]>("/storage/putaway")).data});
  const cartons=useQuery({queryKey:["storage-cartons"],queryFn:async()=> (await api.get<StorageCartonRow[]>("/storage/cartons")).data});
  const locations=useQuery({queryKey:["all-storage-locations"],queryFn:async()=> (await api.get<WarehouseLocation[]>("/storage/locations")).data});
  const search=useQuery({
    queryKey:["storage-search",searchText],
    enabled:searchText.trim().length>0,
    queryFn:async()=> (await api.get<StorageSearchResult[]>("/storage/search",{params:{q:searchText.trim()}})).data,
  });
  const movements=useQuery({queryKey:["location-movements"],queryFn:async()=> (await api.get<Array<{
    id:number;product:string;batch:string;quantity:number;movement_type:string;reason:string;
    from_location:WarehouseLocation|null;to_location:WarehouseLocation|null;created_at:string;
  }>>("/storage/movements")).data});
  const confirm=useMutation({
    mutationFn:async(task:PutawayTaskRow)=>{
      const locationId=manualLocation[task.id];
      const scanned=scannedCode[task.id]?.trim();
      if(!locationId&&!scanned)throw new Error("Select or scan the destination location.");
      return api.post(`/storage/putaway/${task.id}/confirm`,{
        ...(scanned?{scanned_code:scanned}:{location_id:Number(locationId)}),
        override_reason:overrideReason[task.id]||"",
      });
    },
    onSuccess:async()=>{setMessage("Putaway confirmed; the location balance and movement history were updated.");await client.invalidateQueries();},
    onError:error=>setMessage(errorMessage(error)),
  });
  const assignCarton=useMutation({
    mutationFn:async(carton:StorageCartonRow)=>{
      const locationId=cartonDestination[carton.id]||String(carton.location?.id||"");
      if(!locationId)throw new Error("Select the carton destination location.");
      if(carton.status==="STORED"&&carton.location&&Number(locationId)!==carton.location.id){
        const reason=cartonMoveReason[carton.id]?.trim();
        if(!reason||reason.length<3)throw new Error("Enter a reason for moving this stored carton.");
        return api.post(`/storage/cartons/${carton.id}/move`,{location_id:Number(locationId),reason});
      }
      return api.post(`/storage/cartons/${carton.id}/location`,{
        location_id:Number(locationId),
        override_reason:cartonOverride[carton.id]||"",
      });
    },
    onSuccess:async(_response,carton)=>{setMessage(carton.status==="STORED"?"Carton relocated with its stock and location history updated.":"Carton location saved and its location history recorded.");await client.invalidateQueries({queryKey:["storage-cartons"]});await client.invalidateQueries({queryKey:["storage-overview"]});},
    onError:error=>setMessage(errorMessage(error)),
  });
  const sections=overview.data||[];
  const floorName=floors.data?.find(floor=>floor.code===floorCode)?.display_name||"Selected floor";
  const floorCartons=(cartons.data||[]).filter(carton=>carton.location?.floor_code===floorCode);
  const leafLocations=(locations.data||[]).filter(item=>["SECTION","BIN","LOCATION","MIXED"].includes(item.level)&&item.active
    &&!(locations.data||[]).some(child=>child.active&&child.parent_id===item.id));
  const shortLocation=(item:WarehouseLocation)=>item.display_path?.join(" / ")||item.path?.join(" / ")||item.name;
  const destinationFor=(task:PutawayTaskRow)=>{
    const scanned=scannedCode[task.id]?.trim();
    return (scanned?locations.data?.find(item=>item.code===scanned):undefined)
      ||locations.data?.find(item=>item.id===Number(manualLocation[task.id]))
      ||task.suggested_location;
  };
  const needsOverride=(task:PutawayTaskRow)=>{
    const target=destinationFor(task);
    return Boolean(target&&task.suggested_section&&target.storage_letter!==task.suggested_section);
  };
  return <section className="content">
    <PageTitle eyebrow="WAREHOUSE STORAGE" title="A–Z storage" caption={`Showing stock in ${floorName}. Select a letter to view the products and cartons at that floor.`}/>
    {(overview.isError||tasks.isError||locations.isError||cartons.isError)&&<Notice error="Storage data could not be loaded from the backend. Check your permissions and connection."/>}
    <article className="card pad storage-search-card">
      <label className="block-label storage-floor-filter">Floor<select aria-label="Filter A-Z storage by floor" value={floorCode} onChange={event=>setSearchParams({floor:event.target.value})}>{floors.data?.map(floor=><option key={floor.code} value={floor.code}>{floor.display_name}</option>)}</select></label>
      <label className="table-search storage-search"><Search size={16}/><input aria-label="Search warehouse locations" placeholder="Search medicine, product code, batch, carton, rack, shelf or bin" value={searchText} onChange={event=>setSearchText(event.target.value)}/></label>
      {searchText.trim()&&<div className="storage-search-results">
        {search.isError&&<Notice error="Warehouse search failed."/>}
        {search.data?.map((row,index)=><div className="storage-search-row" key={`${row.type}-${row.product_code||row.carton_code||row.code||index}`}>
          <strong>{row.product||row.carton_code||row.name||row.code}</strong><span>{row.type}{row.product_code?` · ${row.product_code}`:""}{row.batch?` · Batch ${row.batch}`:""}{row.section?` · Section ${row.section}`:""}</span>
          {row.locations?.map((location,i)=><small key={`${location.id}-${i}`}>{shortLocation(location)} · {location.code}</small>)}
          {row.path&&<small>{row.path.join(" / ")}</small>}
          {row.expiry_date&&<small>Expiry {row.expiry_date} · {row.quantity?.toLocaleString("en-IN")} units</small>}
        </div>)}
        {search.data&&!search.data.length&&<div className="empty">No matching products, batches, cartons or locations.</div>}
      </div>}
    </article>
    <div className="az-grid">{sections.map(item=><button type="button" className="card az-card" key={item.letter} onClick={()=>navigate(`/storage/${item.letter}?floor=${encodeURIComponent(floorCode)}`)}>
      <strong>{item.letter}</strong><span>{item.products} products · {item.cartons} cartons</span><small>{item.available_stock.toLocaleString("en-IN")} located units · {item.occupied_locations}/{item.locations} locations occupied</small>
      {(item.low_stock_alerts>0||item.near_expiry_items>0||item.pending_putaway>0)&&<small className="az-alerts">{item.low_stock_alerts} low stock · {item.near_expiry_items} near expiry · {item.pending_putaway} putaway</small>}
    </button>)}</div>
    {!!tasks.data?.some(item=>item.status==="PENDING")&&<article className="card table-card storage-putaway">
      <div className="receiving-table-heading"><div><div className="eyebrow">LOCATION CONFIRMATION</div><h2>Pending putaway</h2></div><span>{tasks.data?.filter(item=>item.status==="PENDING").length||0} pending</span></div>
      {tasks.data?.filter(item=>item.status==="PENDING").map(task=><div className="putaway-row" key={task.id}>
        <div className="putaway-product"><strong>{task.product}</strong><small>{task.product_code} · Batch {task.batch} · Exp {task.expiry_date} · {task.quantity.toLocaleString("en-IN")} units</small></div>
        <div className="putaway-suggestion"><span>Suggested: Section {task.suggested_section||"choose location"}</span><small>{task.suggested_location?`${shortLocation(task.suggested_location)} · ${task.suggested_location.code}`:"Choose the Basement section or Ground Floor loose-stock location."}</small></div>
        <label className="block-label">Select location<select value={manualLocation[task.id]||""} onChange={event=>setManualLocation({...manualLocation,[task.id]:event.target.value})}><option value="">Use suggested location</option>{leafLocations.filter(item=>item.level==="MIXED"||item.storage_letter===task.suggested_section).map(item=><option key={item.id} value={item.id}>{shortLocation(item)}</option>)}</select></label>
        <label className="block-label">Scan location QR/barcode<input value={scannedCode[task.id]||""} onChange={event=>setScannedCode({...scannedCode,[task.id]:event.target.value})} placeholder="Optional scanned location code"/></label>
        {needsOverride(task)&&<label className="block-label override-reason">Authorized override reason<input value={overrideReason[task.id]||""} onChange={event=>setOverrideReason({...overrideReason,[task.id]:event.target.value})} placeholder="Required outside the suggested section"/></label>}
        <button className="button primary" disabled={confirm.isPending||!task.suggested_location&&!manualLocation[task.id]&&!scannedCode[task.id]||needsOverride(task)&&!overrideReason[task.id]?.trim()} onClick={()=>confirm.mutate(task)}>{confirm.isPending?"Confirming…":"Confirm putaway"}</button>
      </div>)}
      {message&&<div className={message.startsWith("Request")||message.startsWith("Unable")||message.startsWith("Select")?"notice error":"notice"}>{message}</div>}
    </article>}
    <article className="card table-card storage-putaway">
      <div className="receiving-table-heading"><div><div className="eyebrow">CARTON LOCATIONS</div><h2>Cartons on {floorName} · A–Z</h2><p className="storage-section-help">Choose a Ground Floor location only when moving cartons for loose-item storage.</p></div><span>{floorCartons.length} cartons</span></div>
      {floorCartons.map(carton=>{
        const letters=Array.from(new Set(carton.items.map(item=>item.section)));
        const mixed=carton.mixed||letters.length>1||letters.includes(null);
        const target=locations.data?.find(item=>item.id===Number(cartonDestination[carton.id]));
        const expected=letters.length===1?letters[0]:null;
        const isRelocation=carton.status==="STORED"&&Boolean(carton.location)&&Boolean(target&&target.id!==carton.location?.id);
        const needsOverride=!mixed&&(!expected||Boolean(target&&target.storage_letter!==expected));
        const choices=leafLocations.filter(item=>mixed?item.level==="MIXED":item.level==="LOCATION"&&item.display_path?.[0]==="Ground Floor"&&item.storage_letter===expected);
        const currentBasement=carton.location?.level==="SECTION"&&carton.location.display_path?.[0]==="Basement"?carton.location:null;
        const destinationChoices=currentBasement?[currentBasement,...choices]:choices;
        return <div className="putaway-row carton-putaway-row" key={carton.id}>
          <div className="putaway-product"><strong>{carton.carton_code}</strong><small>GRN {carton.invoice_number} · {carton.status} · {carton.mixed?"MIXED CARTON":"Single section"}</small><small>{carton.items.map(item=>`${item.product} (${item.quantity})`).join(" · ")||"Carton contents not assigned"}</small></div>
          <div className="putaway-suggestion"><span>Contents: {letters.filter(Boolean).join(", ")||"not classified"}</span><small>{carton.location?shortLocation(carton.location):"No actual location assigned"}</small></div>
          <label className="block-label">Destination<select value={cartonDestination[carton.id]||String(carton.location?.id||"")} onChange={event=>setCartonDestination({...cartonDestination,[carton.id]:event.target.value})}><option value="">{mixed?"Choose mixed-carton location":"Move to Ground Floor for loose stock"}</option>{destinationChoices.map(item=><option key={item.id} value={item.id}>{shortLocation(item)}</option>)}</select></label>
          {needsOverride&&<label className="block-label override-reason">Authorized override reason<input value={cartonOverride[carton.id]||""} onChange={event=>setCartonOverride({...cartonOverride,[carton.id]:event.target.value})} placeholder="Required for unclassified or different section"/></label>}
          {isRelocation&&<label className="block-label override-reason">Movement reason<input value={cartonMoveReason[carton.id]||""} onChange={event=>setCartonMoveReason({...cartonMoveReason,[carton.id]:event.target.value})} placeholder="Why is this carton being moved?"/></label>}
          <button className="button primary" disabled={!(cartonDestination[carton.id]||carton.location)||carton.status==="STORED"&&!isRelocation||assignCarton.isPending||needsOverride&&!cartonOverride[carton.id]?.trim()||isRelocation&&(cartonMoveReason[carton.id]||"").trim().length<3} onClick={()=>assignCarton.mutate(carton)}>{assignCarton.isPending?"Saving…":isRelocation?"Move carton":carton.location?"Update carton location":"Assign carton location"}</button>
        </div>;
      })}
      {cartons.data&&!floorCartons.length&&<div className="empty">No stored cartons are currently located on {floorName}.</div>}
      {cartons.isError&&<Notice error="Carton location data could not be loaded."/>}
    </article>
    <article className="card table-card storage-audit"><div className="receiving-table-heading"><div><div className="eyebrow">AUDIT TRAIL</div><h2>Recent location movements</h2></div></div>
      <div className="table-scroll"><table><thead><tr><th>Product / batch</th><th>Movement</th><th>From</th><th>To</th><th>Qty</th><th>Reason</th></tr></thead><tbody>{movements.data?.map(item=><tr key={item.id}><td><strong>{item.product}</strong><small>{item.batch}</small></td><td>{item.movement_type}</td><td>{item.from_location?.code||"Unlocated"}</td><td>{item.to_location?.code||"—"}</td><td>{item.quantity.toLocaleString("en-IN")}</td><td>{item.reason}</td></tr>)}</tbody></table></div>
      {movements.isError&&<div className="empty">Movement history is unavailable.</div>}
    </article>
  </section>;
}
