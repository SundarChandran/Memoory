import { useState } from "react";

import { attachDocuments, documentFileUrl, updateProduct } from "../api.js";
import { ACCEPT, DOC_TYPE_LABELS, MAX_FILES } from "./UploadBill.jsx";

// Labels for fields a later document can fill in (shown as suggestions).
const SUGGESTION_LABELS = {
  brand: "Brand", model: "Model", serial_number: "Serial number",
  purchase_date: "Purchase date", store: "Store", invoice_number: "Invoice number",
  cost: "Cost (INR)", warranty_years: "Warranty (years)", guarantee_years: "Guarantee (years)",
  service_center_contact: "Service centre",
};

// Labels for the field names the backend returns in `missing_fields`.
const FIELD_LABELS = {
  purchase_date: "purchase date",
  store: "store",
  cost: "cost",
  warranty_years: "warranty or guarantee", // either one is enough
};

/**
 * Whole days from today until an ISO date ("2027-01-31"). Negative if it has passed.
 *
 * @param {string} isoDate Date from the API.
 * @param {Date} [today] Injected in tests; defaults to now.
 * @returns {number}
 */
export function daysUntil(isoDate, today = new Date()) {
  const [y, m, d] = isoDate.split("-").map(Number);
  const target = Date.UTC(y, m - 1, d);
  const start = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  return Math.round((target - start) / 86_400_000);
}

/**
 * Formats an ISO date for display, e.g. "31 Jan 2027".
 *
 * @param {string|null} isoDate
 * @returns {string} The date, or "—" when unknown.
 */
export function formatDate(isoDate) {
  if (!isoDate) return "—";
  const [y, m, d] = isoDate.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-IN", {
    day: "numeric", month: "short", year: "numeric",
  });
}

/**
 * True while the product's guarantee (replacement cover) is still running.
 * Replaced products don't show it: their guarantee no longer matters.
 *
 * @param {{guarantee_end_date: string|null, status: string}} product
 * @param {Date} [today]
 */
export function guaranteeActive(product, today = new Date()) {
  const end = product.guarantee_end_date;
  return Boolean(end) && product.status !== "replaced" && daysUntil(end, today) >= 0;
}

/** Green check-circle icon, drawn inline so it needs no image file. */
function CheckIcon() {
  return (
    <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true">
      <circle cx="10" cy="10" r="10" fill="currentColor" />
      <path d="M5.5 10.5l3 3 6-6.5" fill="none" stroke="#fff" strokeWidth="2.2"
        strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/**
 * One product in the list: name, cover dates, warnings, its documents, and actions.
 *
 * "Add document" uploads a file found later (e.g. a guarantee slip). Values on it
 * that the product doesn't have yet are shown as suggestions; nothing changes
 * until the user presses Apply.
 *
 * @param {{
 *   product: object,
 *   onReplace: (id: string) => void,
 *   onChanged: () => void,
 * }} props onChanged reloads the list after documents or fields change.
 */
export default function ProductCard({ product, onReplace, onChanged }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [suggestions, setSuggestions] = useState(null);

  /**
   * Uploads the picked files to this product and keeps any suggestions.
   *
   * @param {Event & {target: HTMLInputElement}} event
   */
  async function handleAttach(event) {
    const files = [...(event.target.files ?? [])];
    event.target.value = "";  // allow picking the same file again later
    if (files.length === 0) return;
    if (files.length > MAX_FILES) {
      setError(`Pick up to ${MAX_FILES} files.`);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await attachDocuments(product.id, files);
      if (result.error) setError(`Saved, but not read: ${result.error}`);
      if (Object.keys(result.suggestions).length > 0) setSuggestions(result.suggestions);
      onChanged();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  /** Copies the suggested values onto the product. */
  async function applySuggestions() {
    setBusy(true);
    try {
      await updateProduct(product.id, suggestions);
      setSuggestions(null);
      onChanged();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  const { warranty_end_date: warrantyEnd } = product;
  // Same 30-day window the notifications will use later.
  const days = warrantyEnd ? daysUntil(warrantyEnd) : null;
  const expiringSoon = product.status === "active" && days !== null && days >= 0 && days <= 30;
  const subtitle = [product.brand, product.model].filter(Boolean).join(" ");

  return (
    <li className="card">
      {guaranteeActive(product) && (
        <span
          className="guarantee-tick"
          role="img"
          aria-label={`Guarantee active until ${formatDate(product.guarantee_end_date)}`}
          title={`Guarantee active until ${formatDate(product.guarantee_end_date)}`}
        >
          <CheckIcon /> Guarantee
        </span>
      )}
      <div className="card-head">
        <h3>{product.name}</h3>
        {expiringSoon && <span className="badge warn">Warranty ends in {days} days</span>}
        {product.lifespan_exceeded && <span className="badge">Past expected lifespan</span>}
      </div>
      {subtitle && <p className="muted">{subtitle}</p>}
      <dl className="facts">
        <dt>Bought</dt><dd>{formatDate(product.purchase_date)}</dd>
        <dt>Warranty until</dt><dd>{formatDate(product.warranty_end_date)}</dd>
        <dt>Guarantee until</dt><dd>{formatDate(product.guarantee_end_date)}</dd>
      </dl>
      {product.missing_fields.length > 0 && (
        <p className="hint">
          Missing: {product.missing_fields.map((f) => FIELD_LABELS[f] ?? f).join(", ")}
        </p>
      )}
      {product.documents?.length > 0 && (
        <ul className="doc-list" aria-label="Documents">
          {product.documents.map((d) => (
            <li key={d.id}>
              <a href={documentFileUrl(d.id)} target="_blank" rel="noreferrer">{d.filename}</a>
              {" · "}{DOC_TYPE_LABELS[d.doc_type] ?? d.doc_type}
            </li>
          ))}
        </ul>
      )}
      {suggestions && (
        <div className="suggestions" role="status">
          <p>Found on the new document:</p>
          <ul>
            {Object.entries(suggestions).map(([field, value]) => (
              <li key={field}>{SUGGESTION_LABELS[field] ?? field}: {value}</li>
            ))}
          </ul>
          <button type="button" className="primary" onClick={applySuggestions} disabled={busy}>Apply</button>
          <button type="button" onClick={() => setSuggestions(null)}>Ignore</button>
        </div>
      )}
      {error && <p role="alert" className="error">{error}</p>}
      <div className="actions">
        <label className={busy ? "button disabled" : "button"}>
          {busy ? "Reading…" : "Add document"}
          <input type="file" accept={ACCEPT} multiple hidden onChange={handleAttach} disabled={busy} />
        </label>
        {product.status !== "replaced" && (
          <button type="button" onClick={() => onReplace(product.id)}>Mark replaced</button>
        )}
      </div>
    </li>
  );
}
