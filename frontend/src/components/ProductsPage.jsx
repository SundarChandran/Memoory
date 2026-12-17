import { useCallback, useEffect, useState } from "react";

import { createProduct, listProducts, replaceProduct } from "../api.js";
import AskBox from "./AskBox.jsx";
import { COVER_KINDS, nextEnding } from "./CoverList.jsx";
import Logo from "./Logo.jsx";
import ProductCard from "./ProductCard.jsx";
import ProductForm from "./ProductForm.jsx";
import UploadBill from "./UploadBill.jsx";

// Tab label -> product status. "Archive" holds products whose cover has ended.
export const TABS = [
  { label: "All", status: "all" },
  { label: "Active", status: "active" },
  { label: "Archive", status: "warranty_expired" },
  { label: "Replaced", status: "replaced" },
];

// Quick filters from the greeting. Each one is a test on a product.
const FOCUS = {
  ending: { label: "Ending in the next 30 days", test: (p) => p.status !== "replaced" && nextEnding(p.covers ?? []) },
  missing: { label: "Missing details", test: (p) => p.status !== "replaced" && p.missing_fields.length > 0 },
};

/**
 * "Good morning" / "Good afternoon" / "Good evening" for the user's local time.
 *
 * @param {Date} [now]
 * @returns {string}
 */
export function greeting(now = new Date()) {
  const hour = now.getHours();
  if (hour < 12) return "Good morning";
  if (hour < 17) return "Good afternoon";
  return "Good evening";
}

/**
 * True if every word of the search text appears somewhere in the product or its
 * covers, so "car insurance" finds a "Swift VXi" with a car insurance cover.
 * Same rule as the MCP server's search_products.
 *
 * @param {object} product
 * @param {string} search Lower-case search text; empty matches everything.
 */
export function matchesSearch(product, search) {
  const words = search.split(/\s+/).filter(Boolean);
  if (words.length === 0) return true;
  const fields = [product.name, product.brand, product.model, product.store];
  for (const cover of product.covers ?? []) {
    fields.push(COVER_KINDS[cover.kind], cover.name, cover.provider, cover.policy_number);
  }
  const text = fields.filter(Boolean).join("\n").toLowerCase();
  return words.every((word) => text.includes(word));
}

/**
 * Products screen: greeting with what needs attention, Ask, tabs with counts,
 * search, the list, and the add panels.
 *
 * All products are loaded once and filtered here, so switching tabs, searching
 * and the quick filters are instant (a household has tens of products, not thousands).
 *
 * @param {{user: {name: string|null, email: string}}} props
 */
export default function ProductsPage({ user }) {
  const [tab, setTab] = useState("active");
  const [products, setProducts] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [search, setSearch] = useState("");
  // Quick filter from the greeting: "ending", "missing" or null.
  const [focus, setFocus] = useState(null);
  // Which add panel is open: "upload" (bill), "manual" (empty form) or null.
  const [panel, setPanel] = useState(null);

  /**
   * Loads all of the user's products from the backend.
   *
   * @param {{quiet?: boolean}} [options] quiet: keep the current list on screen while
   *   reloading (no "Loading…"), so cards keep their state, e.g. open suggestions.
   */
  const load = useCallback(async ({ quiet = false } = {}) => {
    if (!quiet) setLoading(true);
    setError(null);
    try {
      setProducts(await listProducts());
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  /**
   * Marks a product replaced, then refreshes the list.
   *
   * @param {string} id Product id.
   */
  async function handleReplace(id) {
    try {
      await replaceProduct(id);
      await load({ quiet: true });
    } catch (err) {
      setError(err.message);
    }
  }

  /** After a product is saved: close the panel and show the tab it landed in. */
  function handleCreated(product) {
    setPanel(null);
    setFocus(null);
    if (tab !== "all") setTab(product.status);
    load({ quiet: true });
  }

  /** A tab click also clears the quick filter, so the tab shows what it says. */
  function chooseTab(status) {
    setTab(status);
    setFocus(null);
  }

  /** Quick filter from the greeting: shows matches across all tabs; click again to clear. */
  function chooseFocus(name) {
    setFocus(focus === name ? null : name);
    setTab("all");
  }

  const inTab = (p, status) => status === "all" || p.status === status;
  const term = search.trim().toLowerCase();
  const shown = products.filter((p) => inTab(p, tab) && matchesSearch(p, term)
    && (!focus || FOCUS[focus].test(p)));
  const endingCount = products.filter(FOCUS.ending.test).length;
  const missingCount = products.filter(FOCUS.missing.test).length;
  const owned = products.filter((p) => p.status !== "replaced").length;
  const firstName = (user?.name ?? "").split(" ")[0];

  return (
    <section>
      <div className="hello">
        <h1>{greeting()}{firstName && `, ${firstName}`}</h1>
        {!loading && (
          <p>
            {owned === 0
              ? "Upload your first bill and Memoory will keep track of it for you."
              : `Memoory is keeping track of ${owned} ${owned === 1 ? "thing" : "things"} for you.`}
            {endingCount > 0 && (
              <>
                {" "}
                <button type="button" className={`nudge warn${focus === "ending" ? " on" : ""}`}
                  aria-pressed={focus === "ending"} onClick={() => chooseFocus("ending")}>
                  {endingCount} ending soon
                </button>
              </>
            )}
            {missingCount > 0 && (
              <>
                {" "}
                <button type="button" className={`nudge${focus === "missing" ? " on" : ""}`}
                  aria-pressed={focus === "missing"} onClick={() => chooseFocus("missing")}>
                  {missingCount} missing details
                </button>
              </>
            )}
          </p>
        )}
      </div>

      <AskBox />

      <div className="toolbar">
        <nav className="tabs" aria-label="Product lists">
          {TABS.map((t) => {
            const count = products.filter((p) => inTab(p, t.status)).length;
            return (
              <button
                key={t.status}
                type="button"
                className={t.status === tab && !focus ? "tab active" : "tab"}
                aria-pressed={t.status === tab && !focus}
                onClick={() => chooseTab(t.status)}
              >
                {t.label}
                {!loading && <span className="tab-count" aria-hidden="true">{count}</span>}
              </button>
            );
          })}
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

      {products.length > 0 && (
        <div className="search">
          <label htmlFor="search" className="visually-hidden">Find a product</label>
          <input id="search" type="search" placeholder="Find a product, brand or store"
            value={search} onChange={(e) => setSearch(e.target.value)} />
          {focus && (
            <button type="button" className="chip on" onClick={() => setFocus(null)}
              aria-label={`Clear filter: ${FOCUS[focus].label}`}>
              {FOCUS[focus].label} ✕
            </button>
          )}
        </div>
      )}

      {panel === "upload" && <UploadBill onSaved={handleCreated} />}
      {panel === "manual" && <ProductForm onSave={createProduct} onSaved={handleCreated} />}
      {error && <p role="alert" className="error">{error}</p>}

      {loading ? (
        <ul className="product-list" aria-label="Loading">
          {[0, 1, 2].map((i) => <li key={i} className="card skeleton" aria-hidden="true" />)}
        </ul>
      ) : shown.length === 0 ? (
        <div className="empty">
          <Logo size={56} />
          {term || focus ? (
            <p>Nothing matches. Try another word or clear the filter.</p>
          ) : (
            <>
              <p>No products here yet.</p>
              {!panel && tab !== "replaced" && (
                <button type="button" className="primary" onClick={() => setPanel("upload")}>
                  Upload a bill
                </button>
              )}
            </>
          )}
        </div>
      ) : (
        <ul className="product-list">
          {shown.map((p, i) => (
            <ProductCard key={p.id} product={p} onReplace={handleReplace} index={i}
              onChanged={() => load({ quiet: true })} showStatus={tab === "all"} />
          ))}
        </ul>
      )}
    </section>
  );
}
