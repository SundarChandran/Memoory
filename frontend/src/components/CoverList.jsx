import { useState } from "react";

import { addCover, deleteCover } from "../api.js";
import { daysUntil } from "../dates.js";
import { cleanFields } from "./ProductForm.jsx";

// Readable names for cover kinds (same values as the backend's CoverKind).
export const COVER_KINDS = {
  warranty: "Warranty",
  guarantee: "Guarantee",
  extended_warranty: "Extended warranty",
  part: "Part cover",
  insurance: "Insurance",
  amc: "AMC",
};

/**
 * A cover's display name, e.g. "Compressor (part cover)" or "Insurance".
 * The kind isn't repeated when the name already says it ("Car insurance").
 *
 * @param {{kind: string, name: string|null}} cover
 */
export function coverLabel(cover) {
  const kind = COVER_KINDS[cover.kind] ?? cover.kind;
  if (!cover.name) return kind;
  const firstWord = kind.toLowerCase().split(" ")[0];
  return cover.name.toLowerCase().includes(firstWord) ? cover.name : `${cover.name} (${kind.toLowerCase()})`;
}

/**
 * The cover that ends soonest among those still running, if it ends within `days`.
 * Used for the "Insurance ends in 9 days" badge.
 *
 * @param {object[]} covers
 * @param {number} [days]
 * @param {Date} [today]
 * @returns {{cover: object, days: number} | null}
 */
export function nextEnding(covers, days = 30, today = new Date()) {
  const upcoming = covers
    .filter((c) => c.end_date)
    .map((c) => ({ cover: c, days: daysUntil(c.end_date, today) }))
    .filter((x) => x.days >= 0 && x.days <= days)
    .sort((a, b) => a.days - b.days);
  return upcoming[0] ?? null;
}

/**
 * The product's covers (warranty, guarantee, parts, insurance, AMC) with end
 * dates, plus "Add cover" and remove buttons. Ended covers stay as history.
 * Collapsed by default ("Covers (3)"); the card already shows the key date.
 *
 * @param {{
 *   product: object,
 *   formatDate: (iso: string|null) => string,
 *   onChanged: () => void,
 * }} props
 */
export default function CoverList({ product, formatDate, onChanged }) {
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const covers = product.covers ?? [];

  /**
   * Sends the new cover; the backend checks "years or end date".
   *
   * @param {SubmitEvent} event
   */
  async function handleAdd(event) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await addCover(product.id, cleanFields(Object.fromEntries(new FormData(event.currentTarget))));
      setAdding(false);
      onChanged();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  /** @param {object} cover */
  async function handleDelete(cover) {
    if (!window.confirm(`Remove ${coverLabel(cover)}?`)) return;
    try {
      await deleteCover(product.id, cover.id);
      onChanged();
    } catch (err) {
      setError(err.message);
    }
  }

  return (
    <details className="covers" open={adding || undefined}>
      <summary>Covers ({covers.length})</summary>
      {covers.length > 0 && (
        <ul aria-label="Covers">
          {covers.map((c) => {
            const ended = c.end_date && daysUntil(c.end_date) < 0;
            const details = [c.provider, c.policy_number && `Policy ${c.policy_number}`]
              .filter(Boolean).join(" · ");
            return (
              <li key={c.id} className={ended ? "ended" : undefined}>
                <span>
                  {coverLabel(c)}{" "}
                  <span className="muted">
                    {c.end_date ? `${ended ? "ended" : "until"} ${formatDate(c.end_date)}` : "end unknown"}
                  </span>
                  {details && <span className="cover-details">{details}</span>}
                </span>
                <button type="button" className="icon" aria-label={`Remove ${coverLabel(c)}`}
                  onClick={() => handleDelete(c)}>×</button>
              </li>
            );
          })}
        </ul>
      )}

      {adding ? (
        <form className="cover-form" onSubmit={handleAdd} aria-label="Add cover">
          <label>Type
            <select name="kind" defaultValue="insurance">
              {Object.entries(COVER_KINDS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          <label>Name <input name="name" placeholder="e.g. Compressor" /></label>
          <label>Provider <input name="provider" placeholder="e.g. insurer" /></label>
          <label>Policy number <input name="policy_number" /></label>
          <label>Start date <input name="start_date" type="date" /></label>
          <label>End date <input name="end_date" type="date" /></label>
          <label>or Years <input name="years" type="number" step="0.5" min="0" /></label>
          <label>Premium (INR) <input name="premium" type="number" step="0.01" min="0" /></label>
          {error && <p role="alert" className="error">{error}</p>}
          <div className="actions">
            <button type="submit" className="primary" disabled={busy}>Save cover</button>
            <button type="button" onClick={() => { setAdding(false); setError(null); }}>Cancel</button>
          </div>
        </form>
      ) : (
        <>
          {error && <p role="alert" className="error">{error}</p>}
          <button type="button" className="link" onClick={() => setAdding(true)}>+ Add cover</button>
        </>
      )}
    </details>
  );
}
