import { useId, useState } from "react";

// Fields shown in the form. The bill upload pre-fills them; the user can edit any of them.
export const FIELDS = [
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
 * Product form, used for "Add manually" and for reviewing an uploaded bill.
 * Only the name is required; anything left empty shows up later as a missing field.
 *
 * @param {{
 *   onSave: (fields: object) => Promise<object>,
 *   onSaved: (product: object) => void,
 *   initial?: Record<string, string|number>,
 *   questions?: {field: string, question: string}[],
 *   label?: string,
 * }} props
 *   onSave sends the fields to the backend and returns the saved product.
 *   initial pre-fills the inputs (values found on the bill).
 *   questions are shown under the fields the bill didn't have.
 */
export default function ProductForm({ onSave, onSaved, initial = {}, questions = [], label = "Add product" }) {
  const id = useId();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const questionFor = Object.fromEntries(questions.map((q) => [q.field, q.question]));
  // The cover question is about warranty OR guarantee, so highlight both inputs.
  const highlighted = new Set(Object.keys(questionFor));
  if (highlighted.has("warranty_years")) highlighted.add("guarantee_years");

  /**
   * Reads the form, saves it and reports the saved product.
   *
   * @param {SubmitEvent} event
   */
  async function handleSubmit(event) {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(event.currentTarget));
    setSaving(true);
    setError(null);
    try {
      onSaved(await onSave(cleanFields(values)));
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="card form" onSubmit={handleSubmit} aria-label={label}>
      {FIELDS.map(({ name, label: fieldLabel, ...input }) => {
        const question = questionFor[name];
        return (
          <div key={name} className={highlighted.has(name) ? "field needs-answer" : "field"}>
            <label htmlFor={`${id}-${name}`}>{fieldLabel}</label>
            {question && <p id={`${id}-${name}-q`} className="question">{question}</p>}
            <input
              id={`${id}-${name}`}
              name={name}
              defaultValue={initial[name] ?? ""}
              aria-describedby={question ? `${id}-${name}-q` : undefined}
              {...input}
            />
          </div>
        );
      })}
      {error && <p role="alert" className="error">{error}</p>}
      <button type="submit" className="primary" disabled={saving}>
        {saving ? "Saving…" : "Save"}
      </button>
    </form>
  );
}
