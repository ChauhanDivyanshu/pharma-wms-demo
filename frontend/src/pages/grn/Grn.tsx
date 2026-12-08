import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Upload } from "lucide-react";
import { api } from "../../services/api";

import { PageTitle } from "../../components/common/PageTitle";
import { Notice } from "../../components/common/Notice";

export function Grn() {
  const navigate=useNavigate();
  const query=useQuery({queryKey:["grn"],queryFn:async()=> (await api.get<{id:number;invoice_number:string;invoice_date:string;party_name:string;total:number;status:string;expected_cartons:number;verified_cartons:number}[]>("/grn")).data});
  return <section className="content"><PageTitle eyebrow="INWARD DOCUMENTS" title="Goods receipt notes" caption="Review staged carton checks and completed stock receipts." action={<button className="button primary" onClick={()=>navigate("/inward")}><Upload size={15}/> New GRN</button>}/><article className="card table-card">{query.isError&&<Notice error="GRN history could not be loaded from the backend."/>}<div className="table-scroll"><table><thead><tr><th>GRN</th><th>Invoice</th><th>Supplier</th><th>Date</th><th>Total</th><th>Cartons</th><th>Status</th><th></th></tr></thead><tbody>{query.data?.map(d=><tr key={d.id}><td>GRN-{String(d.id).padStart(5,"0")}</td><td className="mono">{d.invoice_number}</td><td>{d.party_name}</td><td>{d.invoice_date}</td><td>₹{d.total.toFixed(2)}</td><td>{d.expected_cartons?`${d.verified_cartons}/${d.expected_cartons}`:"—"}</td><td><span className={d.status==="RECEIVING"?"pill warning":"pill"}>{d.status}</span></td><td><button className="button light" onClick={()=>navigate(`/inward?grn=${d.id}`)}>{d.status==="RECEIVING"?"Verify cartons":"View receipt & labels"}</button></td></tr>)}</tbody></table></div>{query.isLoading&&<div className="empty">Loading GRN history…</div>}{!query.data?.length&&!query.isLoading&&!query.isError&&<div className="empty">No GRNs recorded.</div>}</article></section>;
}
