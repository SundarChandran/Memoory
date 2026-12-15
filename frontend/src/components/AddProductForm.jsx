import { useState } from "react";

import { createProduct } from "../api.js";

// Fields shown in the form. Later, upload + OCR + the LLM will fill these from the bill.
const FIELDS = [
  { name: "name", label: "Product name", type: "text", required: true },
  { name: "brand", label: "Brand", type: "text" },
  { name: "purchase_date", label: "Purchase date", type: "date" },
  { name: "store", label: "Store", type: "text" },
  { name: "cost", label: "Cost (INR)", type: "number", step: "0.01", min: "0" },
  { name: "warranty_years", label: "Warranty (years)", type: "number", step: "0.5", min: "0" },
  { name: "guarantee_years", label: "Guarantee (years)", type: "number", step: "0.5", min: "0" },
];

/**
 * Removes empty values so the backend treats them as "unknown" (null),
 * not as an empty string it would reject for dates and numbers.
 *
 * @param {Record<string, string>} values Raw form values.
 * @returns {Record<string, string>} Only the fields the user filled in.
 */
export function cleanFields(values) {
  return Object.fromEntries(
    Object.entries(values)
      .map(([key, value]) => [key, value.trim()])
      .filter(([, value]) => value !== ""),
  );
}

/**
 * Manual "add product" form. Only the name is required; anything left empty
 * shows up later as a missing field.
 *
 * @param {{onCreated: (product: object) => void}} props
 */
export default function AddProductForm({ onCreated }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  /**
   * Reads the form, sends it to the backend and reports the saved product.
   *
   * @param {SubmitEvent} event
   */
  async function handleSubmit(event) {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(event.currentTarget));
    setSaving(true);
    setError(null);
    try {
      onCreated(await createProduct(cleanFields(values)));
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="card form" onSubmit={handleSubmit} aria-label="Add product">
      {FIELDS.map(({ name, label, ...input }) => (
        <label key={name}>
          {label}
          <input name={name} {...input} />
        </label>
      ))}
      {error && <p role="alert" className="error">{error}</p>}
      <button type="submit" className="primary" disabled={saving}>
        {saving ? "Saving…" : "Save"}
      </button>
    </form>
  );
}
