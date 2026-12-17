import { useState } from "react";

import { attachDocuments, documentFileUrl, updateProduct } from "../api.js";
import { daysUntil, formatDate } from "../dates.js";
import CoverList, { coverLabel, nextEnding } from "./CoverList.jsx";
import { ACCEPT, DOC_TYPE_LABELS, MAX_FILES } from "./UploadBill.jsx";

export { daysUntil, formatDate };

// Labels for fields a later document can fill in (shown as suggestions).
const SUGGESTION_LABELS = {
  brand: "Brand", model: "Model", serial_number: "Serial number",
  purchase_date: "Purchase date", store: "Store", invoice_number: "Invoice number",
  cost: "Cost (INR)", warranty_years: "Warranty (years)", guarantee_years: "Guarantee (years)",
  service_center_contact: "Service centre", covers: "Covers",
};

/**
 * One suggestion as text; covers are listed by name and length.
 *
 * @param {string} field
 * @param {unknown} value
 */
function suggestionText(field, value) {
  if (field !== "covers") return String(value);
  return value.map((c) => `${coverLabel(c)} ${c.years ? `${c.years} years` : `until ${c.end_date}`}`)
    .join(", ");
}

// Labels for the field names the backend returns in `missing_fields`.
const FIELD_LABELS = {
  purchase_date: "purchase date",
  store: "store",
  cost: "cost",
  cover: "warranty, guarantee or other cover", // any one is enough
};

/**
 * True while any guarantee cover (replacement) is still running.
 * Replaced products don't show it: their guarantee no longer matters.
 *
 * @param {{covers: object[], status: string}} product
 * @param {Date} [today]
 */
export function guaranteeActive(product, today = new Date()) {
  return activeGuaranteeEnd(product, today) !== null;
}

/**
 * End date of the latest-running guarantee, or null if none is running.
 *
 * @param {{covers: object[], status: string}} product
 * @param {Date} [today]
 */
function activeGuaranteeEnd(product, today = new Date()) {
  if (product.status === "replaced") return null;
  const ends = (product.covers ?? [])
    .filter((c) => c.kind === "guarantee" && c.end_date && daysUntil(c.end_date, today) >= 0)
    .map((c) => c.end_date)
    .sort();
  return ends.at(-1) ?? null;
}

/**
 * The one date a card shows:
 * - a running guarantee  -> "Guarantee until <its end>"
 * - replaced             -> "Replaced on <date>"
 * - otherwise            -> "Expires on" / "Expired on" <the date the LAST cover ends>
 *   (the same date that moves the product to Archive).
 *
 * @param {{covers?: object[], status: string, replaced_at?: string|null}} product
 * @param {Date} [today]
 * @returns {{label: string, date: string|null, tone: "ok"|"expired"|"plain"}}
 */
export function keyDate(product, today = new Date()) {
  if (product.status === "replaced") {
    return { label: "Replaced on", date: product.replaced_at?.slice(0, 10) ?? null, tone: "plain" };
  }
  const guarantee = activeGuaranteeEnd(product, today);
  if (guarantee) return { label: "Guarantee until", date: guarantee, tone: "ok" };
  const last = (product.covers ?? []).map((c) => c.end_date).filter(Boolean).sort().at(-1);
  if (!last) return { label: "Expires on", date: null, tone: "plain" };
  const ended = daysUntil(last, today) < 0;
  return { label: ended ? "Expired on" : "Expires on", date: last, tone: ended ? "expired" : "plain" };
}

// Shown on cards in the "All" tab, so Archive / Replaced items stand out.
const STATUS_LABELS = { warranty_expired: "Archive", replaced: "Replaced" };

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
 *   showStatus?: boolean,
 *   index?: number,
 * }} props onChanged reloads the list after documents or fields change.
 *   showStatus adds an "Archive" / "Replaced" label (used by the All tab).
 *   index: position in the list, for the staggered entrance.
 */
export default function ProductCard({ product, onReplace, onChanged, showStatus = false, index = 0 }) {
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

  // Same 30-day window the notifications will use later. Replaced products don't need it.
  const ending = product.status === "replaced" ? null : nextEnding(product.covers ?? []);
  const guaranteeEnd = activeGuaranteeEnd(product);
  const shown = keyDate(product);
  const subtitle = [product.brand, product.model].filter(Boolean).join(" ");
  // Colour of the card's top edge: the card's state at a glance.
  const tone = product.status === "replaced" ? "replaced"
    : ending ? "warn"
    : shown.tone === "expired" ? "expired"
    : "ok";

  return (
    // --i staggers the cards' entrance (capped, so a long list doesn't wait).
    <li className={`card tone-${tone}`} style={{ "--i": Math.min(index, 8) }}>
      {guaranteeEnd && (
        <span
          className="guarantee-tick"
          role="img"
          aria-label={`Guarantee active until ${formatDate(guaranteeEnd)}`}
          title={`Guarantee active until ${formatDate(guaranteeEnd)}`}
        >
          <CheckIcon /> Guarantee
        </span>
      )}
      <div className="card-head">
        <h3>{product.name}</h3>
        {ending && (
          <span className="badge warn">
            {coverLabel(ending.cover)} ends {ending.days === 0 ? "today" : `in ${ending.days} days`}
          </span>
        )}
        {product.lifespan_exceeded && <span className="badge">Past expected lifespan</span>}
        {showStatus && STATUS_LABELS[product.status] && (
          <span className="badge">{STATUS_LABELS[product.status]}</span>
        )}
      </div>
      {subtitle && <p className="muted">{subtitle}</p>}
      <dl className="facts">
        <dt>Bought</dt><dd>{formatDate(product.purchase_date)}</dd>
        <dt>{shown.label}</dt>
        <dd className={`key-date ${shown.tone}`}>{formatDate(shown.date)}</dd>
      </dl>
      <CoverList product={product} formatDate={formatDate} onChanged={onChanged} />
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
              <li key={field}>{SUGGESTION_LABELS[field] ?? field}: {suggestionText(field, value)}</li>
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
