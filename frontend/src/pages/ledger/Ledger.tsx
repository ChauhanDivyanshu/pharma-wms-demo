import { useQuery } from "@tanstack/react-query";

import { api } from "../../services/api";

import { PageTitle } from "../../components/common/PageTitle";
import { Notice } from "../../components/common/Notice";

export function Ledger() {
  const query=useQuery({queryKey:["ledger"],queryFn:async()=> (await api.get<{transaction_id:string;product:string;batch:string;quantity:number;movement_type:string;reference:string;created_at:string}[]>("/stock-movements")).data});
  return <section className="content"><PageTitle eyebrow="AUDITABLE INVENTORY" title="Stock movement ledger" caption="Append-only receipt and dispatch movements."/><article className="card table-card">{query.isError&&<Notice error="Stock movements could not be loaded from the backend."/>}<div className="table-scroll"><table><thead><tr><th>Transaction</th><th>Product</th><th>Batch</th><th>Movement</th><th>Qty</th><th>Reference</th><th>Timestamp</th></tr></thead><tbody>{query.data?.map(m=><tr key={m.transaction_id}><td className="mono">{m.transaction_id}</td><td>{m.product}</td><td className="mono">{m.batch}</td><td><span className="pill">{m.movement_type}</span></td><td>{m.quantity>0?"+":""}{m.quantity}</td><td>{m.reference}</td><td>{new Date(m.created_at).toLocaleString()}</td></tr>)}</tbody></table></div>{query.isLoading&&<div className="empty">Loading stock movements…</div>}{!query.data?.length&&!query.isLoading&&!query.isError&&<div className="empty">No stock movements recorded.</div>}</article></section>;
}
