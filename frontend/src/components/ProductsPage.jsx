import { useCallback, useEffect, useState } from "react";

import { listProducts, replaceProduct } from "../api.js";
import AddProductForm from "./AddProductForm.jsx";
import ProductCard from "./ProductCard.jsx";

// Tab label -> backend status. "Archive" holds products whose cover has ended.
export const TABS = [
  { label: "Active", status: "active" },
  { label: "Archive", status: "warranty_expired" },
  { label: "Replaced", status: "replaced" },
];

/** Products screen: tabs for Active / Archive / Replaced, the list, and the add form. */
export default function ProductsPage() {
  const [tab, setTab] = useState(TABS[0].status);
  const [products, setProducts] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [showForm, setShowForm] = useState(false);

  /** Loads the products for the selected tab from the backend. */
  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setProducts(await listProducts(tab));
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

  /** After a product is saved: close the form and show the tab it landed in. */
  function handleCreated(product) {
    setShowForm(false);
    if (product.status === tab) load();
    else setTab(product.status);
  }

  return (
    <section>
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
        <button type="button" className="primary" onClick={() => setShowForm((v) => !v)}>
          {showForm ? "Close" : "Add product"}
        </button>
      </div>

      {showForm && <AddProductForm onCreated={handleCreated} />}
      {error && <p role="alert" className="error">{error}</p>}

      {loading ? (
        <p className="muted">Loading…</p>
      ) : products.length === 0 ? (
        <p className="muted">No products here yet.</p>
      ) : (
        <ul className="product-list">
          {products.map((p) => (
            <ProductCard key={p.id} product={p} onReplace={handleReplace} />
          ))}
        </ul>
      )}
    </section>
  );
}
