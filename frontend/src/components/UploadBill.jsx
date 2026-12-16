import { useState } from "react";

import { confirmDocument, uploadDocument } from "../api.js";
import ProductForm from "./ProductForm.jsx";

const ACCEPT = ".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png";

/**
 * Upload a bill, then review what was found and answer questions for missing details.
 *
 * Step 1: pick a file -> the backend reads it (OCR + LLM), a few seconds.
 * Step 2: the form opens pre-filled. Missing fields show the LLM's question.
 *         Nothing is saved as a product until the user presses Save.
 *
 * @param {{onSaved: (product: object) => void}} props
 */
export default function UploadBill({ onSaved }) {
  const [document, setDocument] = useState(null);
  const [reading, setReading] = useState(false);
  const [error, setError] = useState(null);

  /**
   * Uploads the picked file and keeps the extraction result for review.
   *
   * @param {Event & {target: HTMLInputElement}} event
   */
  async function handleFile(event) {
    const file = event.target.files?.[0];
    if (!file) return;
    setReading(true);
    setError(null);
    try {
      setDocument(await uploadDocument(file));
    } catch (err) {
      setError(err.message);
    } finally {
      setReading(false);
    }
  }

  if (!document) {
    return (
      <div className="card upload">
        <label className="upload-pick">
          Choose a bill (PDF, JPG or PNG, up to 10 MB)
          <input type="file" accept={ACCEPT} onChange={handleFile} disabled={reading} />
        </label>
        {reading && <p className="muted" role="status">Reading your bill… this takes a few seconds.</p>}
        {error && <p role="alert" className="error">{error}</p>}
      </div>
    );
  }

  const failed = document.extraction_status === "failed";
  return (
    <div>
      {failed ? (
        <p role="alert" className="error">
          {document.error} You can fill in the details yourself.
        </p>
      ) : (
        <p className="muted">
          Check the details we found on <strong>{document.filename}</strong>
          {document.questions.length > 0 && " and answer the highlighted questions"}.
        </p>
      )}
      <ProductForm
        label="Review bill"
        initial={document.fields}
        questions={document.questions}
        onSave={(fields) => confirmDocument(document.id, fields)}
        onSaved={onSaved}
      />
    </div>
  );
}
