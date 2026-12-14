import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { api, type Product } from "../../services/api";
import { PageTitle } from "../../components/common/PageTitle";
import { Notice } from "../../components/common/Notice";

export function Inventory() {
  const query = useQuery({ queryKey: ["products"], queryFn: async () => (await api.get<Product[]>("/products")).data });
  const [filter, setFilter] = useState("");
  const products = (query.data || []).filter(product =>
    `${product.name} ${product.code} ${product.hsn}`.toLowerCase().includes(filter.trim().toLowerCase()),
  );
  return <section className="content">
    <PageTitle eyebrow="STOCK CONTROL" title="Product inventory" caption="Live available stock with its current warehouse location."/>
    <article className="card table-card">
      {query.isError && <Notice error="Product inventory could not be loaded from the backend."/>}
      <div className="table-toolbar">
        <label className="table-search"><Search size={15}/><input aria-label="Search products" placeholder="Search products, codes, HSN…" value={filter} onChange={event => setFilter(event.target.value)}/></label>
        <span>{query.isError ? "No live data" : query.isLoading ? "Loading…" : `${products.length} products`}</span>
      </div>
      <div className="table-scroll"><table><thead><tr><th>Product</th><th>HSN</th><th>Pack</th><th>Manufacturer</th><th>MRP</th><th>Available stock</th><th>Current location</th></tr></thead>
        <tbody>{products.map(product => <tr key={product.id}>
          <td><strong>{product.name}</strong><small>{product.code}</small></td><td className="mono">{product.hsn}</td>
          <td>{product.pack}</td><td>{product.manufacturer}</td><td>₹{product.mrp.toFixed(2)}</td>
          <td>{(product.available_stock || 0).toLocaleString("en-IN")} {product.unit}</td>
          <td className="inventory-location">{product.stock_locations?.length ? product.stock_locations.map(location => <small key={location.id}>{location.display_path?.join(" / ") || location.path?.join(" / ") || location.name} · {location.quantity.toLocaleString("en-IN")}</small>) : <span>—</span>}</td>
        </tr>)}</tbody></table></div>
      {query.isLoading && <div className="empty">Loading products…</div>}
      {query.isError && <div className="empty">No live inventory data is available.</div>}
      {query.data && !products.length && <div className="empty">No products match this search.</div>}
    </article>
  </section>;
}
