import { useState } from "react";

import { confirmUpload, uploadDocuments } from "../api.js";
import ProductForm from "./ProductForm.jsx";

export const ACCEPT = ".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png";
export const MAX_FILES = 5;

// Readable names for the document types the backend returns.
export const DOC_TYPE_LABELS = {
  bill: "Bill",
  warranty_card: "Warranty card",
  guarantee_card: "Guarantee slip",
  extended_warranty: "Extended warranty",
  service_report: "Service report",
  other: "Other",
};

/**
 * Upload a product's documents, then review what was found and answer questions.
 *
 * Step 1: pick 1-5 files for ONE product (bill + guarantee slip, ...). The backend
 *         reads them together (OCR + one LLM call), a few seconds.
 * Step 2: the form opens pre-filled. Missing fields show the LLM's question.
 *         Nothing is saved as a product until the user presses Save.
 *
 * @param {{onSaved: (product: object) => void}} props
 */
export default function UploadBill({ onSaved }) {
  const [upload, setUpload] = useState(null);
  const [reading, setReading] = useState(false);
  const [error, setError] = useState(null);

  /**
   * Uploads the picked files and keeps the extraction result for review.
   *
   * @param {Event & {target: HTMLInputElement}} event
   */
  async function handleFiles(event) {
    const files = [...(event.target.files ?? [])];
    if (files.length === 0) return;
    if (files.length > MAX_FILES) {
      setError(`Pick up to ${MAX_FILES} files for one product.`);
      return;
    }
    setReading(true);
    setError(null);
    try {
      setUpload(await uploadDocuments(files));
    } catch (err) {
      setError(err.message);
    } finally {
      setReading(false);
    }
  }

  if (!upload) {
    return (
      <div className="card upload">
        <label className="upload-pick">
          Choose the bill and any warranty card or guarantee slip for one product
          (PDF, JPG or PNG, up to {MAX_FILES} files, 10 MB each)
          <input type="file" accept={ACCEPT} multiple onChange={handleFiles} disabled={reading} />
        </label>
        {reading && <p className="muted" role="status">Reading your documents… this takes a few seconds.</p>}
        {error && <p role="alert" className="error">{error}</p>}
      </div>
    );
  }

  const ids = upload.documents.map((d) => d.id);
  return (
    <div>
      <ul className="doc-list" aria-label="Uploaded documents">
        {upload.documents.map((d) => (
          <li key={d.id}>
            {d.filename} · {DOC_TYPE_LABELS[d.doc_type] ?? d.doc_type}
            {d.extraction_status === "failed" && <span className="error"> · not readable: {d.error}</span>}
          </li>
        ))}
      </ul>
      {upload.status === "failed" ? (
        <p role="alert" className="error">{upload.error} You can fill in the details yourself.</p>
      ) : (
        <p className="muted">
          Check the details we found
          {upload.questions.length > 0 && " and answer the highlighted questions"}.
        </p>
      )}
      <ProductForm
        label="Review bill"
        initial={upload.fields}
        questions={upload.questions}
        onSave={(fields, options) => confirmUpload(ids, fields, options)}
        onSaved={onSaved}
      />
    </div>
  );
}
