import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Trash2, Upload } from "lucide-react";
import { api, testApiConnection } from "../../services/api";
import { PageTitle } from "../../components/common/PageTitle";
import { Notice } from "../../components/common/Notice";
import { errorMessage } from "../../utils/errorMessage";

interface GrnSummary {
  id: number;
  invoice_number: string;
  invoice_date: string;
  party_name: string;
  total: number;
  status: string;
  expected_cartons: number;
  verified_cartons: number;
  can_delete_test_data: boolean;
}

export function Grn() {
  const navigate = useNavigate();
  const client = useQueryClient();
  const [message, setMessage] = useState("");
  const [messageError, setMessageError] = useState(false);
  const query = useQuery({ queryKey: ["grn"], queryFn: async () => (await api.get<GrnSummary[]>("/grn")).data });
  const remove = useMutation({
    mutationFn: async (id: number) => api.delete(`/grn/${id}`),
    onSuccess: async (response) => {
      setMessageError(false);
      const result = response.data as {removed_batches?:number; removed_stock_units?:number};
      setMessage(result.removed_stock_units
        ? `GRN deleted. ${result.removed_stock_units.toLocaleString("en-IN")} stock units from ${result.removed_batches ?? 0} batch(es) removed from inventory. Product master data was kept.`
        : "GRN deleted. No posted stock was attached; product master data was kept.");
      await client.invalidateQueries();
    },
    onError: async (error) => {
      const detail = errorMessage(error);
      setMessageError(true);
      if (detail.startsWith("The backend could not be reached.")) {
        try {
          await testApiConnection(api.defaults.baseURL || "");
          await client.invalidateQueries({ queryKey: ["grn"] });
          setMessageError(false);
          setMessage("The delete request had a temporary connection error. Backend is reachable now and GRN history was refreshed; check the invoice status before retrying.");
          return;
        } catch { /* Keep the original connection error when the health check also fails. */ }
      }
      setMessage(detail);
    },
  });

  return <section className="content">
    <PageTitle eyebrow="INWARD DOCUMENTS" title="Goods receipt notes" caption="Review staged invoices and completed stock receipts." action={<button className="button primary" onClick={() => navigate("/inward")}><Upload size={15} /> New GRN</button>} />
    <article className="card table-card">
      {query.isError && <Notice error="GRN history could not be loaded from the backend." />}
      {message && <div className={messageError ? "notice error" : "notice"} role={messageError ? "alert" : "status"}>{message}</div>}
      {query.data?.some(item => item.can_delete_test_data) && <div className="bottom-note">Super Admin test cleanup removes this GRN's own on-hand batch stock and tags, even after internal putaway or relocation. Product master data stays. Reserved, picked, dispatched or mismatched stock is protected.</div>}
      {query.data?.length && !query.data.some(item => item.can_delete_test_data) ? <div className="bottom-note">Invoice test-data deletion is available to the Super Admin. Ask a Super Admin to open this GRN history page and remove eligible test receipts.</div> : null}
      <div className="table-scroll"><table><thead><tr><th>GRN</th><th>Invoice</th><th>Supplier</th><th>Date</th><th>Total</th><th>Cartons</th><th>Status</th><th>Actions</th></tr></thead><tbody>
        {query.data?.map((item) => <tr key={item.id}>
          <td>GRN-{String(item.id).padStart(5, "0")}</td><td className="mono">{item.invoice_number || "—"}</td><td>{item.party_name || "—"}</td><td>{item.invoice_date || "—"}</td>
          <td>₹{item.total.toFixed(2)}</td><td>{item.status==="REVIEW"?item.expected_cartons?`OCR: ${item.expected_cartons} cases · review pending`:"Review pending":item.expected_cartons?`${item.verified_cartons}/${item.expected_cartons}`:"—"}</td>
          <td><span className={item.status === "RECEIVING" || item.status === "REVIEW" ? "pill warning" : "pill"}>{item.status}</span></td>
          <td className="action-cell">
            <button className="button light" onClick={() => navigate(`/inward?grn=${item.id}`)}>{item.status === "RECEIVING" ? "Verify cartons" : item.status === "REVIEW" ? "Continue review" : "View receipt & labels"}</button>
            {item.can_delete_test_data && <button className="button destructive" disabled={remove.isPending} onClick={() => {
              if (window.confirm(`Permanently delete invoice ${item.invoice_number || item.id} and remove its own on-hand inventory and tags? Product master data will remain. Reserved, picked, dispatched or mismatched stock cannot be deleted.`)) {
                setMessage(""); setMessageError(false); remove.mutate(item.id);
              }
            }}><Trash2 size={14} /> Delete source invoice</button>}
          </td>
        </tr>)}
      </tbody></table></div>
      {query.isLoading && <div className="empty">Loading GRN history…</div>}
      {!query.data?.length && !query.isLoading && !query.isError && <div className="empty">No GRNs recorded.</div>}
    </article>
  </section>;
}
