import { useEffect, useState } from "react";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, type Contact, type Product, type Warehouse as WarehouseRecord, type WarehouseLocation } from "../../services/api";

import { PageTitle } from "../../components/common/PageTitle";
import { Notice } from "../../components/common/Notice";
import { errorMessage } from "../../utils/errorMessage";

type MasterTab = "warehouses" | "products" | "suppliers" | "customers";

export function MasterData() {
  const [tab,setTab]=useState<MasterTab>("warehouses");
  const client=useQueryClient();
  const warehouses=useQuery({queryKey:["warehouses"],queryFn:async()=> (await api.get<WarehouseRecord[]>("/warehouses")).data});
  const products=useQuery({queryKey:["products"],queryFn:async()=> (await api.get<Product[]>("/products")).data});
  const contacts=useQuery({queryKey:[tab],queryFn:async()=> (await api.get<Contact[]>(`/${tab}`)).data,enabled:tab==="suppliers"||tab==="customers"});
  const [warehouseForm,setWarehouseForm]=useState({code:"",name:"",address:""});
  const [warehouseMessage,setWarehouseMessage]=useState("");
  const [selectedWarehouse,setSelectedWarehouse]=useState("");
  const locations=useQuery({queryKey:["locations",selectedWarehouse],queryFn:async()=> (await api.get<WarehouseLocation[]>(`/warehouses/${selectedWarehouse}/locations`)).data,enabled:Boolean(selectedWarehouse)});
  const [locationForm,setLocationForm]=useState({code:"",name:"",level:"FLOOR",parent_id:"",storage_letter:""});
  const [productForm,setProductForm]=useState({code:"",name:"",hsn:"",pack:"",manufacturer:"",category:"",subcategory:"",unit:"unit",purchase_price_paise:0,selling_price_paise:0,tax_rate_bps:0,minimum_stock:0,reorder_level:0,mrp_paise:0,storage_section:""});
  const [editingProduct,setEditingProduct]=useState<number|null>(null);
  const [productMessage,setProductMessage]=useState("");
  const [productError,setProductError]=useState(false);
  const [contactForm,setContactForm]=useState({code:"",name:"",gstin:"",phone:"",email:"",address:""});
  const [editingContact,setEditingContact]=useState<number|null>(null);
  const [contactMessage,setContactMessage]=useState("");

  useEffect(()=>{if(!selectedWarehouse&&warehouses.data?.length)setSelectedWarehouse(String(warehouses.data[0].id));},[selectedWarehouse,warehouses.data]);

  const createWarehouse=useMutation({mutationFn:async()=>api.post("/warehouses",warehouseForm),onSuccess:async()=>{setWarehouseForm({code:"",name:"",address:""});setWarehouseMessage("Warehouse created.");await client.invalidateQueries({queryKey:["warehouses"]});},onError:e=>setWarehouseMessage(errorMessage(e))});
  const createLocation=useMutation({mutationFn:async()=>api.post(`/warehouses/${selectedWarehouse}/locations`,{...locationForm,parent_id:locationForm.parent_id?Number(locationForm.parent_id):null,storage_letter:locationForm.storage_letter||null}),onSuccess:async()=>{setLocationForm({...locationForm,code:"",name:"",parent_id:""});setWarehouseMessage("Storage location created.");await client.invalidateQueries({queryKey:["locations",selectedWarehouse]});await client.invalidateQueries({queryKey:["all-storage-locations"]});await client.invalidateQueries({queryKey:["storage-overview"]});},onError:e=>setWarehouseMessage(errorMessage(e))});
  const archiveWarehouse=useMutation({mutationFn:async(id:number)=>api.patch(`/warehouses/${id}`,{active:false}),onSuccess:async()=>client.invalidateQueries({queryKey:["warehouses"]}),onError:e=>setWarehouseMessage(errorMessage(e))});
  const saveProduct=useMutation({mutationFn:async()=>{const payload={...productForm,storage_section:productForm.storage_section||null};return editingProduct?api.patch(`/products/${editingProduct}`,payload):api.post("/products",payload);},onSuccess:async()=>{setProductForm({code:"",name:"",hsn:"",pack:"",manufacturer:"",category:"",subcategory:"",unit:"unit",purchase_price_paise:0,selling_price_paise:0,tax_rate_bps:0,minimum_stock:0,reorder_level:0,mrp_paise:0,storage_section:""});setEditingProduct(null);setProductError(false);setProductMessage("Product saved.");await client.invalidateQueries({queryKey:["products"]});await client.invalidateQueries({queryKey:["storage-overview"]});},onError:e=>{setProductError(true);setProductMessage(errorMessage(e));}});
  const archiveProduct=useMutation({mutationFn:async(id:number)=>api.patch(`/products/${id}`,{active:false}),onSuccess:async()=>{setProductError(false);setProductMessage("Product deactivated.");await client.invalidateQueries({queryKey:["products"]});},onError:e=>{setProductError(true);setProductMessage(errorMessage(e));}});
  const deleteProduct=useMutation({mutationFn:async(id:number)=>api.delete(`/products/${id}`),onSuccess:async()=>{setProductError(false);setProductMessage("Unused product deleted.");await client.invalidateQueries({queryKey:["products"]});await client.invalidateQueries({queryKey:["batches"]});await client.invalidateQueries({queryKey:["storage-overview"]});},onError:e=>{setProductError(true);setProductMessage(errorMessage(e));}});
  const saveContact=useMutation({mutationFn:async()=>editingContact?api.patch(`/${tab}/${editingContact}`,contactForm):api.post(`/${tab}`,contactForm),onSuccess:async()=>{setContactForm({code:"",name:"",gstin:"",phone:"",email:"",address:""});setEditingContact(null);setContactMessage("Contact saved.");await client.invalidateQueries({queryKey:[tab]});},onError:e=>setContactMessage(errorMessage(e))});
  const archiveContact=useMutation({mutationFn:async(id:number)=>api.patch(`/${tab}/${id}`,{active:false}),onSuccess:async()=>client.invalidateQueries({queryKey:[tab]}),onError:e=>setContactMessage(errorMessage(e))});

  const productField=(key:keyof typeof productForm,label:string,type="text")=><label key={key} className="block-label">{label}<input type={type} min={type==="number"?0:undefined} value={productForm[key]} onChange={event=>setProductForm({...productForm,[key]:type==="number"?Number(event.target.value):event.target.value})} required={key==="code"||key==="name"}/></label>;
  const contactField=(key:keyof typeof contactForm,label:string)=><label key={key} className="block-label">{label}<input value={contactForm[key]} onChange={event=>setContactForm({...contactForm,[key]:event.target.value})} required={key==="code"||key==="name"}/></label>;
  const tabs:MasterTab[]=["warehouses","products","suppliers","customers"];

  return <section className="content"><PageTitle eyebrow="CONFIGURATION" title="Master data" caption="Configure warehouses, pharmaceutical products, suppliers and customers using the secured API."/>
    <div className="master-tabs">{tabs.map(item=><button key={item} className={tab===item?"button primary":"button secondary"} onClick={()=>setTab(item)}>{item[0].toUpperCase()+item.slice(1)}</button>)}</div>
    {warehouses.isError&&<Notice error="Warehouse records could not be loaded from the backend."/>}
    {products.isError&&<Notice error="Product records could not be loaded from the backend."/>}
    {contacts.isError&&<Notice error="Contact records could not be loaded from the backend."/>}
    {locations.isError&&<Notice error="Storage locations could not be loaded from the backend."/>}
    {tab==="warehouses"&&<div className="workflow-grid master-grid">
      <article className="card pad"><div className="section-title"><span className="step">01</span><div><h2>Warehouse register</h2><p>Create or safely deactivate a warehouse</p></div></div>
        <form onSubmit={event=>{event.preventDefault();createWarehouse.mutate();}}>
          <label className="block-label">Warehouse code<input value={warehouseForm.code} onChange={event=>setWarehouseForm({...warehouseForm,code:event.target.value})} required/></label>
          <label className="block-label">Name<input value={warehouseForm.name} onChange={event=>setWarehouseForm({...warehouseForm,name:event.target.value})} required/></label>
          <label className="block-label">Address<input value={warehouseForm.address} onChange={event=>setWarehouseForm({...warehouseForm,address:event.target.value})}/></label>
          <button className="button primary wide" disabled={createWarehouse.isPending}>{createWarehouse.isPending?"Saving…":"Create warehouse"}</button>
        </form>
        {warehouseMessage&&<div className={warehouseMessage.startsWith("Request")||warehouseMessage.startsWith("Could")||warehouseMessage.startsWith("Insufficient")?"notice error":"notice"}>{warehouseMessage}</div>}
        <div className="master-list">{warehouses.data?.map(item=><div className="master-row" key={item.id}><button className="master-select" onClick={()=>setSelectedWarehouse(String(item.id))}><strong>{item.name}</strong><small>{item.code} · {item.address||"No address"}</small></button>{item.active?<button className="button light" onClick={()=>{if(window.confirm(`Deactivate warehouse ${item.name}?`))archiveWarehouse.mutate(item.id);}}>Deactivate</button>:<span className="pill">INACTIVE</span>}</div>)}</div>
      </article>
      <article className="card pad"><div className="section-title"><span className="step">02</span><div><h2>Storage hierarchy</h2><p>Warehouse → floor → zone → rack → shelf → bin → location</p></div></div>
        <label className="block-label">Warehouse<select value={selectedWarehouse} onChange={event=>setSelectedWarehouse(event.target.value)}><option value="">Select warehouse</option>{warehouses.data?.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        <form onSubmit={event=>{event.preventDefault();createLocation.mutate();}}>
          <div className="field-grid"><label>Level<select value={locationForm.level} onChange={event=>setLocationForm({...locationForm,level:event.target.value,parent_id:"",storage_letter:""})}>{["FLOOR","ZONE","SECTION","RACK","SHELF","BIN","LOCATION","MIXED"].map(level=><option key={level}>{level}</option>)}</select></label>
            {locationForm.level!=="FLOOR"&&<label>Parent<select value={locationForm.parent_id} onChange={event=>setLocationForm({...locationForm,parent_id:event.target.value})} required><option value="">Select parent</option>{locations.data?.filter(item=>{
              const allowed:Record<string,string[]>={ZONE:["FLOOR"],SECTION:["FLOOR"],RACK:["ZONE","SECTION"],SHELF:["RACK"],BIN:["SHELF"],LOCATION:["BIN"],MIXED:["FLOOR"]};
              return allowed[locationForm.level]?.includes(item.level);
            }).map(item=><option key={item.id} value={item.id}>{item.code} · {item.name}</option>)}</select></label>}
          </div>
          {locationForm.level==="SECTION"&&<label className="block-label">Alphabetical section<select value={locationForm.storage_letter} onChange={event=>setLocationForm({...locationForm,storage_letter:event.target.value})} required><option value="">Select A–Z</option>{"ABCDEFGHIJKLMNOPQRSTUVWXYZ".split("").map(letter=><option key={letter}>{letter}</option>)}</select></label>}
          <label className="block-label">Code<input value={locationForm.code} onChange={event=>setLocationForm({...locationForm,code:event.target.value})} required/></label>
          <label className="block-label">Name<input value={locationForm.name} onChange={event=>setLocationForm({...locationForm,name:event.target.value})} required/></label>
          <button className="button primary wide" disabled={!selectedWarehouse||createLocation.isPending}>{createLocation.isPending?"Saving…":"Add storage location"}</button>
        </form>
        <div className="master-list">{locations.data?.map(item=><div className="master-row" key={item.id}><span><strong>{item.level} · {item.name}</strong><small>{item.code} · parent {item.parent_id??"—"}</small></span></div>)}</div>
      </article>
    </div>}
    {tab==="products"&&<div className="workflow-grid master-grid">
      <article className="card pad"><div className="section-title"><span className="step">01</span><div><h2>{editingProduct?"Edit product":"Product master"}</h2><p>Prices use paise; tax uses basis points.</p></div></div>
        <form onSubmit={event=>{event.preventDefault();saveProduct.mutate();}}>
          <div className="field-grid">{productField("code","Product code")}{productField("name","Product name")}{productField("hsn","HSN")}{productField("category","Category")}{productField("subcategory","Subcategory")}{productField("manufacturer","Manufacturer")}{productField("pack","Packaging")}{productField("unit","Stock unit")}<label className="block-label">Manual storage section override<select value={productForm.storage_section} onChange={event=>setProductForm({...productForm,storage_section:event.target.value})}><option value="">Automatic from product name</option>{"ABCDEFGHIJKLMNOPQRSTUVWXYZ".split("").map(letter=><option key={letter}>{letter}</option>)}</select></label>{productField("purchase_price_paise","Purchase price (paise)","number")}{productField("selling_price_paise","Selling price (paise)","number")}{productField("mrp_paise","MRP (paise)","number")}{productField("tax_rate_bps","Tax (basis points)","number")}{productField("minimum_stock","Minimum stock","number")}{productField("reorder_level","Reorder level","number")}</div>
          <div className="form-actions"><button className="button primary" disabled={saveProduct.isPending}>{saveProduct.isPending?"Saving…":editingProduct?"Save changes":"Create product"}</button>{editingProduct&&<button type="button" className="button secondary" onClick={()=>setEditingProduct(null)}>Cancel edit</button>}</div>
        </form>
        {productMessage&&<div className={productError?"notice error":"notice"} role={productError?"alert":"status"}>{productMessage}</div>}
      </article>
      <article className="card table-card"><div className="table-scroll"><table><thead><tr><th>Product</th><th>Category</th><th>Pack / unit</th><th>Storage section</th><th>Tax bps</th><th>Status</th><th>Actions</th></tr></thead><tbody>{products.data?.map(item=><tr key={item.id}><td><strong>{item.name}</strong><small>{item.code} · HSN {item.hsn}</small></td><td>{item.category||"—"}</td><td>{item.pack||"—"} / {item.unit}</td><td>{item.suggested_section||"Manual assignment required"}{item.storage_section?` · override ${item.storage_section}`:""}</td><td>{item.tax_rate_bps}</td><td>{item.active?"ACTIVE":"INACTIVE"}</td><td><button className="button light" onClick={()=>{setEditingProduct(item.id);setProductForm({code:item.code,name:item.name,hsn:item.hsn,pack:item.pack,manufacturer:item.manufacturer,category:item.category,subcategory:item.subcategory,unit:item.unit,purchase_price_paise:item.purchase_price_paise,selling_price_paise:item.selling_price_paise,tax_rate_bps:item.tax_rate_bps,minimum_stock:item.minimum_stock,reorder_level:item.reorder_level,mrp_paise:item.mrp_paise,storage_section:item.storage_section||""});}}>Edit</button>{item.active&&<button className="button light" onClick={()=>{if(window.confirm(`Deactivate ${item.name}?`))archiveProduct.mutate(item.id);}}>Deactivate</button>}<button className="button destructive" disabled={deleteProduct.isPending} onClick={()=>{if(window.confirm(`Permanently delete ${item.name}? Deletion is allowed only when it has no batches, stock, or transaction history. Otherwise deactivate it to preserve records.`)){setProductError(false);deleteProduct.mutate(item.id);}}}>Delete</button></td></tr>)}</tbody></table></div></article>
    </div>}
    {(tab==="suppliers"||tab==="customers")&&<div className="workflow-grid master-grid">
      <article className="card pad"><div className="section-title"><span className="step">01</span><div><h2>{editingContact?"Edit contact":tab==="suppliers"?"Supplier register":"Customer register"}</h2><p>Maintain verified business contact details</p></div></div>
        <form onSubmit={event=>{event.preventDefault();saveContact.mutate();}}><div className="field-grid">{contactField("code","Code")}{contactField("name","Name")}{contactField("gstin","GSTIN")}{contactField("phone","Phone")}{contactField("email","Email")}{contactField("address","Address")}</div>
          <div className="form-actions"><button className="button primary" disabled={saveContact.isPending}>{saveContact.isPending?"Saving…":editingContact?"Save changes":"Create contact"}</button>{editingContact&&<button type="button" className="button secondary" onClick={()=>setEditingContact(null)}>Cancel edit</button>}</div>
        </form>{contactMessage&&<div className="notice">{contactMessage}</div>}
      </article>
      <article className="card table-card"><div className="table-scroll"><table><thead><tr><th>Code</th><th>Name</th><th>GSTIN</th><th>Phone</th><th>Status</th><th>Actions</th></tr></thead><tbody>{contacts.data?.map(item=><tr key={item.id}><td className="mono">{item.code}</td><td>{item.name}<small>{item.email}</small></td><td>{item.gstin||"—"}</td><td>{item.phone||"—"}</td><td>{item.active?"ACTIVE":"INACTIVE"}</td><td><button className="button light" onClick={()=>{setEditingContact(item.id);setContactForm({code:item.code,name:item.name,gstin:item.gstin,phone:item.phone,email:item.email,address:item.address});}}>Edit</button>{item.active&&<button className="button light" onClick={()=>{if(window.confirm(`Deactivate ${item.name}?`))archiveContact.mutate(item.id);}}>Deactivate</button>}</td></tr>)}</tbody></table></div>{contacts.isLoading&&<div className="empty">Loading…</div>}</article>
    </div>}
  </section>;
}
