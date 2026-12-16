import { useCallback, useEffect, useState } from "react";

import { createProduct, listProducts, replaceProduct } from "../api.js";
import AskBox from "./AskBox.jsx";
import ProductCard from "./ProductCard.jsx";
import ProductForm from "./ProductForm.jsx";
import UploadBill from "./UploadBill.jsx";

// Tab label -> backend status. "Archive" holds products whose cover has ended.
// "All" sends no status filter.
export const TABS = [
  { label: "All", status: "all" },
  { label: "Active", status: "active" },
  { label: "Archive", status: "warranty_expired" },
  { label: "Replaced", status: "replaced" },
];

/** Products screen: tabs for Active / Archive / Replaced, the list, and the add panels. */
export default function ProductsPage() {
  const [tab, setTab] = useState("active");
  const [products, setProducts] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  // Which add panel is open: "upload" (bill), "manual" (empty form) or null.
  const [panel, setPanel] = useState(null);

  /**
   * Loads the products for the selected tab from the backend.
   *
   * @param {{quiet?: boolean}} [options] quiet: keep the current list on screen while
   *   reloading (no "Loading…"), so cards keep their state, e.g. open suggestions.
   */
  const load = useCallback(async ({ quiet = false } = {}) => {
    if (!quiet) setLoading(true);
    setError(null);
    try {
      setProducts(await listProducts(tab === "all" ? undefined : tab));
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, [tab]);

  // Reload whenever the tab changes.
  useEffect(() => {
    load();
  }, [load]);

  /**
   * Marks a product replaced, then refreshes the list (it leaves the current tab).
   *
   * @param {string} id Product id.
   */
  async function handleReplace(id) {
    try {
      await replaceProduct(id);
      await load();
    } catch (err) {
      setError(err.message);
    }
  }

  /** After a product is saved: close the panel and show the tab it landed in. */
  function handleCreated(product) {
    setPanel(null);
    if (tab === "all" || product.status === tab) load();
    else setTab(product.status);
  }

  return (
    <section>
      <AskBox />
      <div className="toolbar">
        <nav className="tabs" aria-label="Product lists">
          {TABS.map((t) => (
            <button
              key={t.status}
              type="button"
              className={t.status === tab ? "tab active" : "tab"}
              aria-pressed={t.status === tab}
              onClick={() => setTab(t.status)}
            >
              {t.label}
            </button>
          ))}
        </nav>
        {panel ? (
          <button type="button" onClick={() => setPanel(null)}>Close</button>
        ) : (
          <div className="actions">
            <button type="button" className="primary" onClick={() => setPanel("upload")}>
              Upload bill
            </button>
            <button type="button" onClick={() => setPanel("manual")}>Add manually</button>
          </div>
        )}
      </div>

      {panel === "upload" && <UploadBill onSaved={handleCreated} />}
      {panel === "manual" && <ProductForm onSave={createProduct} onSaved={handleCreated} />}
      {error && <p role="alert" className="error">{error}</p>}

      {loading ? (
        <p className="muted">Loading…</p>
      ) : products.length === 0 ? (
        <p className="muted">No products here yet.</p>
      ) : (
        <ul className="product-list">
          {products.map((p) => (
            <ProductCard key={p.id} product={p} onReplace={handleReplace}
              onChanged={() => load({ quiet: true })} showStatus={tab === "all"} />
          ))}
        </ul>
      )}
    </section>
  );
}
