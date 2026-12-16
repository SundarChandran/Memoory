// Every call to the FastAPI backend goes through this file.
// The session lives in an httpOnly cookie set by the backend, so the browser
// sends it for us; JavaScript never sees or stores the token.

const API_URL = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

/** Error thrown for any non-2xx response. `status` lets callers treat 401 specially. */
export class ApiError extends Error {
  /**
   * @param {number} status HTTP status code.
   * @param {string} message Readable message (FastAPI's `detail` when present).
   */
  constructor(status, message) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/**
 * Calls the backend and returns the parsed JSON body.
 *
 * @param {string} path Path after the API base URL, e.g. "/products".
 * @param {RequestInit & {json?: unknown}} [options] fetch options; `json` is sent as a JSON body.
 * @returns {Promise<any>} Parsed JSON, or null for 204 No Content.
 * @throws {ApiError} When the response status is not 2xx.
 */
export async function apiFetch(path, { json, headers, ...options } = {}) {
  const response = await fetch(`${API_URL}${path}`, {
    ...options,
    // "include" sends the session cookie to the API on another port (5173 -> 8000).
    credentials: "include",
    headers: json === undefined ? headers : { "Content-Type": "application/json", ...headers },
    body: json === undefined ? options.body : JSON.stringify(json),
  });

  if (response.status === 204) return null;
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ApiError(response.status, readableDetail(body) ?? response.statusText);
  }
  return body;
}

/**
 * Turns FastAPI's `detail` (a string, or a list of validation errors) into one line.
 *
 * @param {any} body Parsed error body, possibly null.
 * @returns {string | null} The message, or null if the body has no detail.
 */
function readableDetail(body) {
  const detail = body?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((d) => d.msg).join("; ");
  return null;
}

/**
 * Returns the logged-in user, or null when there is no valid session.
 *
 * @returns {Promise<{id: string, email: string, name: string|null, avatar_url: string|null} | null>}
 */
export async function getMe() {
  try {
    return await apiFetch("/auth/me");
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return null;
    throw error;
  }
}

/**
 * Sends Google's ID token to the backend, which verifies it and sets the session cookie.
 *
 * @param {string} credential The ID token from the Google button.
 * @returns {Promise<object>} The logged-in user.
 */
export function loginWithGoogle(credential) {
  return apiFetch("/auth/google", { method: "POST", json: { credential } });
}

/** Clears the session cookie on the backend. */
export function logout() {
  return apiFetch("/auth/logout", { method: "POST" });
}

/**
 * Lists the current user's products, newest first.
 *
 * @param {"active"|"warranty_expired"|"replaced"} [status] Only products with this status.
 * @returns {Promise<object[]>}
 */
export function listProducts(status) {
  const query = status ? `?status=${encodeURIComponent(status)}` : "";
  return apiFetch(`/products${query}`);
}

/**
 * Creates a product. The backend computes end dates, status and missing fields.
 *
 * @param {object} fields At least `name`; empty fields should be left out.
 * @returns {Promise<object>} The saved product.
 */
export function createProduct(fields) {
  return apiFetch("/products", { method: "POST", json: fields });
}

/**
 * Marks a product as replaced; it moves to the Replaced tab for good.
 *
 * @param {string} id Product id.
 * @returns {Promise<object>} The updated product.
 */
export function replaceProduct(id) {
  return apiFetch(`/products/${id}/replace`, { method: "POST" });
}

/**
 * Uploads a bill (PDF, JPG or PNG). The backend stores it, reads it (OCR) and
 * asks the LLM for the product details. Takes a few seconds.
 *
 * @param {File} file The file the user picked.
 * @returns {Promise<{id: string, extraction_status: "review"|"failed", error: string|null,
 *   fields: object, questions: {field: string, question: string}[]}>}
 */
export function uploadDocument(file) {
  const form = new FormData();
  form.append("file", file);
  // No Content-Type header: the browser sets multipart/form-data with the boundary.
  return apiFetch("/documents", { method: "POST", body: form });
}

/**
 * Saves the reviewed bill details as a product and links the bill to it.
 *
 * @param {string} documentId Id from `uploadDocument`.
 * @param {object} fields What the user checked, edited and answered.
 * @returns {Promise<object>} The new product.
 */
export function confirmDocument(documentId, fields) {
  return apiFetch(`/documents/${documentId}/confirm`, { method: "POST", json: fields });
}
