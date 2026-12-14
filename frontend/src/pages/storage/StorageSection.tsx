import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
import { ArrowLeft, ArrowRight, Printer, Search, X } from "lucide-react";
import { api, type Batch, type Product, type WarehouseLocation } from "../../services/api";
import { loadCartonLabel } from "../../services/labelData";
import type { PrintLabelJob } from "../../services/printer";
import { TrackedLabelPrintDialog } from "../../components/printing/TrackedLabelPrintDialog";
import { PageTitle } from "../../components/common/PageTitle";
import { Notice } from "../../components/common/Notice";
import { errorMessage } from "../../utils/errorMessage";
import "../../styles/warehouse-updates.css";

type SectionSummary = {
  letter: string; products: number; cartons: number; available_stock: number;
  occupied_locations: number; empty_locations: number; low_stock_alerts: number;
  near_expiry_items: number; pending_putaway: number; locations: number;
};
type Task = {
  id: number; carton_id?: number | null; document_id: number; batch_id: number; product: string; product_code: string;
  batch: string; expiry_date: string; quantity: number; suggested_section: string | null;
  suggested_location: WarehouseLocation | null; destination_location: WarehouseLocation | null;
  status: string;
};
type Carton = {
  id: number; carton_code: string; grn_id: number; grn_number?: string; grn_status?: string;
  invoice_number: string; status: string; verification_status?: string; mixed: boolean;
  location: WarehouseLocation | null; expected_quantity?: number; actual_quantity?: number | null;
  physically_present?: boolean | null; variance_quantity?: number | null; label_available?: boolean;
  storage_section?: string | null; product?: string; product_code?: string; batch?: string; expiry_date?: string;
  items: {product: string; product_code: string; batch: string; expiry_date: string; quantity: number; section: string | null}[];
};
type Movement = {
  id: number; batch_id: number; product: string; batch: string; quantity: number;
  movement_type: string; reference: string; reason: string; created_at: string; created_by: string;
  from_location: WarehouseLocation | null; to_location: WarehouseLocation | null;
};
type CartonMovement = Omit<Movement, "batch_id" | "product" | "batch" | "quantity" | "movement_type" | "reference">;
const count = (value: number | undefined) => value === undefined ? "—" : value.toLocaleString("en-IN");
const grnName = (carton: Carton) => carton.grn_number || `GRN-${String(carton.grn_id).padStart(5, "0")}`;
const when = (value: string) => value ? new Date(value).toLocaleString() : "—";
const locationText = (location: WarehouseLocation | null) => location ? `${location.display_path?.join(" / ") || location.path?.join(" / ") || location.name} · ${location.code}` : "Not assigned";

export function StorageSection({letter}: {letter: string}) {
  const section = letter.toUpperCase();
  const validSection = /^[A-Z]$/.test(section);
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const floorCode = searchParams.get("floor") || "WH01-BSMT";
  const client = useQueryClient();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [locationFilter, setLocationFilter] = useState("");
  const [expiryBefore, setExpiryBefore] = useState("");
  const [selectedCarton, setSelectedCarton] = useState<number | null>(null);
  const [destinations, setDestinations] = useState<Record<number, string>>({});
  const [scannedCodes, setScannedCodes] = useState<Record<number, string>>({});
  const [reasons, setReasons] = useState<Record<number, string>>({});
  const [printJobs, setPrintJobs] = useState<PrintLabelJob[] | null>(null);
  const [loadingLabel, setLoadingLabel] = useState<number | null>(null);
  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useState("");
  const overview = useQuery({queryKey: ["storage-overview", floorCode], queryFn: async () => (await api.get<SectionSummary[]>("/storage/overview", {params:{floor_code:floorCode}})).data, enabled: validSection});
  const floors = useQuery({queryKey:["storage-floors"],queryFn:async()=> (await api.get<Array<{code:string;name:string;display_name:string}>>("/storage/floors")).data,enabled:validSection});
  const products = useQuery({queryKey: ["products"], queryFn: async () => (await api.get<Product[]>("/products")).data, enabled: validSection});
  const batches = useQuery({queryKey: ["section-balances", floorCode, section], queryFn: async () => (await api.get<Batch[]>("/storage/section-balances", {params:{floor_code:floorCode,letter:section}})).data, enabled: validSection});
  const cartons = useQuery({queryKey: ["storage-cartons"], queryFn: async () => (await api.get<Carton[]>("/storage/cartons")).data, enabled: validSection});
  const locations = useQuery({queryKey: ["all-storage-locations"], queryFn: async () => (await api.get<WarehouseLocation[]>("/storage/locations")).data, enabled: validSection});
  const tasks = useQuery({queryKey: ["putaway"], queryFn: async () => (await api.get<Task[]>("/storage/putaway")).data, enabled: validSection});
  const movements = useQuery({queryKey: ["location-movements"], queryFn: async () => (await api.get<Movement[]>("/storage/movements")).data, enabled: validSection});
  const cartonHistory = useQuery({queryKey: ["carton-location-history", selectedCarton], queryFn: async () => (await api.get<CartonMovement[]>(`/storage/cartons/${selectedCarton}/movements`)).data, enabled: selectedCarton !== null});
  const confirm = useMutation({
    mutationFn: async (task: Task) => {
      const scanned = scannedCodes[task.id]?.trim();
      const destination = Number(destinations[task.id]) || task.suggested_location?.id;
      if (!scanned && !destination) throw new Error("Choose a configured bin or scan its location code.");
      if (!scanned) {
        const selected = locations.data?.find(location => location.id === destination);
        const mixed = cartons.data?.find(carton => carton.id === task.carton_id)?.mixed || false;
        if (!selected?.active || (mixed ? selected.level !== "MIXED" : !["SECTION", "BIN", "LOCATION"].includes(selected.level))) {
          throw new Error(mixed ? "Choose a designated mixed location for this carton." : "Choose a Basement section or active Ground Floor location.");
        }
      }
      return api.post(`/storage/putaway/${task.id}/confirm`, {
        ...(scanned ? {scanned_code: scanned} : {location_id: destination}),
        override_reason: reasons[task.id]?.trim() || "",
      });
    },
    onSuccess: async () => {
      setActionError(""); setNotice("Putaway confirmed. Location balances updated without adding another receipt.");
      await Promise.all(["putaway", "storage-overview", "storage-cartons", "location-movements", "carton-location-history", "batches", "products"].map(key => client.invalidateQueries({queryKey: [key]})));
    },
    onError: error => {setNotice(""); setActionError(errorMessage(error));},
  });

  const productIds = new Set((batches.data || []).map(batch => batch.product_id));
  const sectionProducts = (products.data || []).filter(product => productIds.has(product.id));
  const sectionBatches = batches.data || [];
  const batchIds = new Set(sectionBatches.map(batch => batch.id));
  const sectionLocations = (locations.data || []).filter(location => location.floor_code === floorCode && location.storage_letter === section
    && ["SECTION", "BIN", "LOCATION"].includes(location.level));
  const locationIds = new Set(sectionLocations.map(location => location.id));
  const leafLocations = (locations.data || []).filter(location => location.active && ["BIN", "LOCATION", "MIXED"].includes(location.level)
    && !(locations.data || []).some(child => child.active && child.parent_id === location.id));
  const sectionCartons = (cartons.data || []).filter(carton => carton.location?.floor_code === floorCode && (carton.storage_section === section || carton.location?.storage_letter === section || carton.items.some(item => item.section === section)));
  const sectionTasks = (tasks.data || []).filter(task => task.suggested_section === section && task.status === "PENDING");
  const summary = overview.data?.find(item => item.letter === section);
  const query = search.trim().toLowerCase();
  const filterLocationIds = new Set<number>();
  if (locationFilter) {
    filterLocationIds.add(Number(locationFilter));
    let changed = true;
    while (changed) {
      changed = false;
      for (const location of locations.data || []) {
        if (location.parent_id && filterLocationIds.has(location.parent_id) && !filterLocationIds.has(location.id)) {
          filterLocationIds.add(location.id); changed = true;
        }
      }
    }
  }
  const filteredCartons = sectionCartons.filter(carton => {
    const text = [carton.carton_code, grnName(carton), carton.invoice_number, carton.product, carton.product_code, carton.batch, locationText(carton.location), ...carton.items.flatMap(item => [item.product, item.product_code, item.batch])].join(" ").toLowerCase();
    return (!query || text.includes(query)) && (!status || (status === "LOCATED" ? Boolean(carton.location) : status === "UNLOCATED" ? !carton.location : carton.verification_status === status))
      && (!locationFilter || filterLocationIds.has(carton.location?.id || 0))
      && (!expiryBefore || (carton.expiry_date && carton.expiry_date <= expiryBefore) || carton.items.some(item => item.expiry_date && item.expiry_date <= expiryBefore));
  });
  const relevantMovements = (movements.data || []).filter(item => batchIds.has(item.batch_id) || locationIds.has(item.from_location?.id || 0) || locationIds.has(item.to_location?.id || 0));
  const chosenCarton = sectionCartons.find(carton => carton.id === selectedCarton);
  const loadLabel = async (cartonId: number) => {
    setLoadingLabel(cartonId); setActionError("");
    try {setPrintJobs([await loadCartonLabel(cartonId)]);} catch (error) {setActionError(errorMessage(error));}
    finally {setLoadingLabel(null);}
  };
  const loading = overview.isLoading || products.isLoading || batches.isLoading || cartons.isLoading || locations.isLoading || tasks.isLoading || floors.isLoading;
  const errors = [overview, products, batches, cartons, locations, tasks, floors].filter(result => result.isError);
  if (!validSection) return <section className="content"><Notice error="Choose a storage section between A and Z."/><button className="button secondary" onClick={() => navigate("/storage")}>Back to A–Z storage</button></section>;

  return <section className="content warehouse-section-page">
    <button className="button light wh-back" onClick={() => navigate(`/storage?floor=${encodeURIComponent(floorCode)}`)}><ArrowLeft size={16}/> A–Z storage</button>
    <PageTitle eyebrow={`${floors.data?.find(floor=>floor.code===floorCode)?.display_name||"WAREHOUSE"} · SECTION ${section}`} title={`Section ${section}`} caption={`Products and cartons currently recorded in ${floors.data?.find(floor=>floor.code===floorCode)?.display_name||"this floor"}.`}/>
    {loading && <div className="notice" role="status">Loading section {section}…</div>}
    {errors.length > 0 && <Notice error="Some section data could not be loaded. Check your connection and permissions; unavailable metrics are shown as —."/>}
    {actionError && <Notice error={actionError}/>}
    {notice && <div className="notice" role="status">{notice}</div>}
    <div className="wh-metrics">
      {[
        ["Products", products.data ? sectionProducts.length : undefined],
        ["Related cartons", cartons.data ? sectionCartons.length : undefined],
        ["Physically located units", summary?.available_stock],
        ["Occupied locations", summary?.occupied_locations],
        ["Empty storage locations", summary?.empty_locations],
        ["Low-stock products", summary?.low_stock_alerts],
        ["Batches expiring within 90 days", summary?.near_expiry_items],
      ].map(([label, value]) => <article className="card wh-metric" key={String(label)}><span>{label}</span><strong>{count(value as number | undefined)}</strong></article>)}
    </div>
      <p className="wh-explanation">Cartons are stored in Basement under this letter. Ground Floor locations are for loose stock. “Empty storage locations” counts usable destinations with no stock.</p>

    <article className="card pad wh-section">
      <div className="card-heading"><div><div className="eyebrow">STORAGE LOCATIONS</div><h2>Section {section} locations</h2></div><span>{sectionLocations.length} locations</span></div>
      <div className="wh-locations">{sectionLocations.map(location => <button className={`wh-location${locationFilter === String(location.id) ? " selected" : ""}`} key={location.id} onClick={() => setLocationFilter(locationFilter === String(location.id) ? "" : String(location.id))}>
        <span>{location.display_path?.[0] === "Basement" ? "Cartons" : "Loose stock"}</span><strong>{location.display_path?.join(" / ") || location.name}</strong><code>{location.code}</code>
      </button>)}</div>
      {!locations.isLoading && !locations.isError && sectionLocations.length === 0 && <div className="empty">No storage locations configured under section {section}.</div>}
    </article>

    <article className="card table-card wh-section">
      <div className="receiving-table-heading"><div><div className="eyebrow">CARTON TRACEABILITY</div><h2>Receiving and placement</h2></div><span>{filteredCartons.length} / {sectionCartons.length} cartons</span></div>
      <div className="wh-filters">
        <label className="wh-search"><Search size={16}/><input placeholder="Product, batch, GRN, invoice or carton" aria-label="Search section cartons" value={search} onChange={event => setSearch(event.target.value)}/></label>
        <label>Status<select value={status} onChange={event => setStatus(event.target.value)}><option value="">All statuses</option><option value="LOCATED">Location assigned</option><option value="UNLOCATED">No location assigned</option><option value="MATCHED">Matched</option><option value="SHORTAGE">Shortage</option><option value="EXCESS">Excess</option><option value="MISSING">Missing carton</option><option value="PENDING">Unverified</option></select></label>
        <label>Location<select value={locationFilter} onChange={event => setLocationFilter(event.target.value)}><option value="">All locations</option>{sectionLocations.map(location => <option key={location.id} value={location.id}>{location.code} · {location.name}</option>)}</select></label>
        <label>Expiry on or before<input type="date" value={expiryBefore} onChange={event => setExpiryBefore(event.target.value)}/></label>
        <button className="button light" onClick={() => {setSearch(""); setStatus(""); setLocationFilter(""); setExpiryBefore("");}}>Clear</button>
      </div>
      <div className="table-scroll"><table><thead><tr><th>Carton / GRN</th><th>Product / batch</th><th>Received quantity</th><th>Variance</th><th>Location</th><th>Status</th><th>Actions</th></tr></thead><tbody>
        {filteredCartons.map(carton => <tr key={carton.id}>
          <td><strong className="mono">{carton.carton_code}</strong><small>{grnName(carton)} · Invoice {carton.invoice_number || "—"}</small></td>
          <td>{carton.items.length ? carton.items.map((item, index) => <div className="wh-cell-line" key={`${item.product_code}-${item.batch}-${index}`}><strong>{item.product}</strong><small>{item.product_code} · {item.batch} · Exp {item.expiry_date}</small></div>) : <div className="wh-cell-line"><strong>{carton.product || "Contents not assigned"}</strong><small>{carton.product_code} · {carton.batch || "—"} · Exp {carton.expiry_date || "—"}</small></div>}</td>
          <td>{carton.actual_quantity !== undefined && carton.actual_quantity !== null ? count(carton.actual_quantity) : carton.verification_status === "PENDING" ? "Unverified" : count(carton.items.reduce((sum, item) => sum + item.quantity, 0))}<small>Receipt quantity; see current batch balance below</small></td>
          <td><span className={`wh-status ${(carton.variance_quantity || 0) === 0 ? "" : "warning"}`}>{carton.variance_quantity ? `${carton.variance_quantity > 0 ? "+" : ""}${carton.variance_quantity} ${carton.variance_quantity < 0 ? "shortage" : "excess"}` : carton.verification_status === "PENDING" ? "Pending" : "No variance"}</span></td>
          <td>{carton.location?.display_path?.join(" / ") || carton.location?.code || "Pending assignment"}<small>{carton.location?.code}</small></td>
          <td><span className="wh-status">{carton.verification_status || carton.status}</span><small>GRN {carton.grn_status || carton.status}</small></td>
          <td><div className="wh-actions"><button className="button light" onClick={() => setSelectedCarton(carton.id)}>View details</button><button className="button light" disabled={loadingLabel !== null || carton.label_available === false || carton.physically_present === false || carton.verification_status === "PENDING"} onClick={() => void loadLabel(carton.id)}><Printer size={14}/>{loadingLabel === carton.id ? "Loading…" : "Print label"}</button></div></td>
        </tr>)}
      </tbody></table></div>
      {!cartons.isLoading && !cartons.isError && filteredCartons.length === 0 && <div className="empty">No cartons match this section and the selected filters.</div>}
    </article>

    {chosenCarton && <article className="card pad wh-section" aria-label="Selected carton history">
      <div className="card-heading"><div><div className="eyebrow">{grnName(chosenCarton)}</div><h2>{chosenCarton.carton_code}</h2></div><button className="button light" onClick={() => setSelectedCarton(null)} aria-label="Close carton details"><X size={16}/></button></div>
      <p className="wh-explanation">Invoice {chosenCarton.invoice_number || "—"} · {locationText(chosenCarton.location)}</p>
      <button className="button secondary" onClick={() => navigate(`/inward?grn=${chosenCarton.grn_id}`)}>Open receiving record <ArrowRight size={14}/></button>
      <h3>Carton location history</h3>
      {cartonHistory.isLoading && <div className="empty">Loading carton history…</div>}
      {cartonHistory.isError && <Notice error={errorMessage(cartonHistory.error)}/>}
      {cartonHistory.data?.map(item => <div className="wh-history-row" key={item.id}><strong>{item.from_location?.code || "Unassigned"} → {item.to_location?.code || "—"}</strong><span>{item.reason}</span><small>{when(item.created_at)} · {item.created_by}</small></div>)}
      {cartonHistory.data?.length === 0 && <div className="empty">No physical location movements recorded for this carton yet.</div>}
    </article>}

    {sectionTasks.length > 0 && <article className="card table-card wh-section">
      <div className="receiving-table-heading"><div><div className="eyebrow">LOCATION CONFIRMATION</div><h2>Pending putaway</h2></div><span>{sectionTasks.length} tasks</span></div>
      {sectionTasks.map(task => {
        const mixedCarton = (cartons.data || []).find(carton => carton.id === task.carton_id)?.mixed || false;
        const taskLocations = leafLocations.filter(location => mixedCarton ? location.level === "MIXED" : location.level !== "MIXED");
        const target = taskLocations.find(location => location.id === (Number(destinations[task.id]) || task.suggested_location?.id));
        return <div className="wh-putaway" key={task.id}>
          <div><strong>{task.product}</strong><small>{task.product_code} · Batch {task.batch} · {count(task.quantity)} units · GRN-{String(task.document_id).padStart(5, "0")}</small><small>{mixedCarton ? "Mixed carton: use the same designated mixed location for every item." : `Suggested: ${task.suggested_location?.code || "No bin configured"}`}</small></div>
          <label>Destination bin<select value={destinations[task.id] || String(target?.id || "")} onChange={event => setDestinations({...destinations, [task.id]: event.target.value})}><option value="">Choose location</option>{taskLocations.map(location => <option key={location.id} value={location.id}>{location.storage_letter || "Mixed"} · {location.code}</option>)}</select></label>
          <label>Scan destination<input value={scannedCodes[task.id] || ""} onChange={event => setScannedCodes({...scannedCodes, [task.id]: event.target.value})} placeholder="Scan bin/location code" onKeyDown={event => {if (event.key === "Enter") {event.preventDefault(); if (!confirm.isPending) confirm.mutate(task);}}}/></label>
          {!mixedCarton && (scannedCodes[task.id] || (target && target.storage_letter !== section)) && <label>Override remark<input value={reasons[task.id] || ""} onChange={event => setReasons({...reasons, [task.id]: event.target.value})} placeholder="Required if section differs"/></label>}
          <button className="button primary" disabled={confirm.isPending || (!scannedCodes[task.id]?.trim() && !target)} onClick={() => confirm.mutate(task)}>{confirm.isPending && confirm.variables?.id === task.id ? "Confirming…" : "Confirm putaway"}</button>
        </div>;
      })}
    </article>}

    <article className="card table-card wh-section"><div className="receiving-table-heading"><div><div className="eyebrow">PRODUCT BATCH BALANCES</div><h2>Medicines assigned to section {section}</h2></div></div>
      <div className="table-scroll"><table><thead><tr><th>Medicine</th><th>Batch</th><th>Expiry</th><th>Current units</th><th>Quality</th><th>Recorded batch location</th></tr></thead><tbody>{sectionBatches.filter(batch => !query || `${batch.product} ${batch.batch_number}`.toLowerCase().includes(query)).map(batch => <tr key={batch.id}><td>{batch.product}<small>{sectionProducts.find(product => product.id === batch.product_id)?.code}</small></td><td>{batch.batch_number}</td><td>{batch.expiry_date}</td><td>{count(batch.quantity)}</td><td><span className={`wh-status ${batch.quality_status !== "RELEASED" ? "warning" : ""}`} title={batch.quality_status === "QUARANTINED" ? "Quality hold: stock remains recorded but cannot be dispatched until Quality releases it." : undefined}>{batch.quality_status}</span>{batch.quality_status === "QUARANTINED" && <small>Quality hold · not dispatchable</small>}</td><td>{batch.location || "Unlocated"}</td></tr>)}</tbody></table></div>
      {!batches.isLoading && !batches.isError && !sectionBatches.length && <div className="empty">No batch records for medicines in section {section}.</div>}
      <p className="wh-explanation wh-pad">Batch balances are current totals for these products across locations. Carton receipt quantities above are historical and may differ after dispatch.</p>
    </article>
    <article className="card table-card wh-section"><div className="receiving-table-heading"><div><div className="eyebrow">LOCATION HISTORY</div><h2>Recent section movements</h2></div><span>Latest 500 movements</span></div>
      {movements.isError && <Notice error={errorMessage(movements.error)}/>}
      <div className="table-scroll"><table><thead><tr><th>Date / operator</th><th>Product / batch</th><th>Movement / reference</th><th>From → to</th><th>Quantity</th><th>Reason</th></tr></thead><tbody>{relevantMovements.map(item => <tr key={item.id}><td>{when(item.created_at)}<small>{item.created_by}</small></td><td>{item.product}<small>{item.batch}</small></td><td>{item.movement_type}<small>{item.reference}</small></td><td>{item.from_location?.code || "Unlocated"} → {item.to_location?.code || "—"}</td><td>{count(item.quantity)}</td><td>{item.reason}</td></tr>)}</tbody></table></div>
      {!movements.isLoading && !movements.isError && !relevantMovements.length && <div className="empty">No recent recorded movements for this section.</div>}
    </article>
    {printJobs && <TrackedLabelPrintDialog jobs={printJobs} onClose={() => setPrintJobs(null)}/>}
  </section>;
}
