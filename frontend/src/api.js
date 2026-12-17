// Every call to the FastAPI backend goes through this file.
// The session lives in an httpOnly cookie set by the backend, so the browser
// sends it for us; JavaScript never sees or stores the token.

import { config } from "./config.js";

const API_URL = config.apiUrl;

/**
 * Error thrown for any non-2xx response. `status` lets callers treat 401 specially;
 * `code` is set for errors the UI handles, e.g. "duplicate" or "possible_duplicate".
 */
export class ApiError extends Error {
  /**
   * @param {number} status HTTP status code.
   * @param {string} message Readable message (FastAPI's `detail` when present).
   * @param {{code?: string, product_id?: string}} [info] Extra fields from an object `detail`.
   */
  constructor(status, message, info = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = info.code ?? null;
    this.productId = info.product_id ?? null;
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
    const detail = body?.detail;
    const info = detail && typeof detail === "object" && !Array.isArray(detail) ? detail : {};
    throw new ApiError(response.status, readableDetail(body) ?? response.statusText, info);
  }
  return body;
}

/**
 * Turns FastAPI's `detail` (a string, a list of validation errors, or an
 * object with a `message`) into one line.
 *
 * @param {any} body Parsed error body, possibly null.
 * @returns {string | null} The message, or null if the body has no detail.
 */
function readableDetail(body) {
  const detail = body?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((d) => d.msg).join("; ");
  if (typeof detail?.message === "string") return detail.message;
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

/** Query string for the "Save anyway" choice after a possible-duplicate warning. */
function duplicateQuery(allowDuplicate) {
  return allowDuplicate ? "?allow_duplicate=true" : "";
}

/**
 * Creates a product. The backend computes end dates, status and missing fields,
 * and checks for duplicates first (409 with code "duplicate" / "possible_duplicate").
 *
 * @param {object} fields At least `name`; empty fields should be left out.
 * @param {{allowDuplicate?: boolean}} [options] true after the user chose "Save anyway".
 * @returns {Promise<object>} The saved product.
 */
export function createProduct(fields, { allowDuplicate = false } = {}) {
  return apiFetch(`/products${duplicateQuery(allowDuplicate)}`, { method: "POST", json: fields });
}

/**
 * Changes only the fields sent, e.g. applying values found on a guarantee slip.
 *
 * @param {string} id Product id.
 * @param {object} fields Fields to change.
 * @returns {Promise<object>} The updated product.
 */
export function updateProduct(id, fields) {
  return apiFetch(`/products/${id}`, { method: "PATCH", json: fields });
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
 * Wraps files in multipart form data. No Content-Type header is set on the
 * request: the browser adds multipart/form-data with the right boundary.
 *
 * @param {File[]} files
 */
function filesForm(files) {
  const form = new FormData();
  for (const file of files) form.append("files", file);
  return form;
}

/**
 * Uploads 1-5 files for ONE product, e.g. the bill and a guarantee slip.
 * The backend stores them, reads them (OCR) and asks the LLM once for the
 * product details. Takes a few seconds.
 *
 * @param {File[]} files
 * @returns {Promise<{status: "review"|"failed", error: string|null, fields: object,
 *   questions: {field: string, question: string}[], documents: object[]}>}
 */
export function uploadDocuments(files) {
  return apiFetch("/documents", { method: "POST", body: filesForm(files) });
}

/**
 * Saves the reviewed details as a product and links the uploaded files to it.
 *
 * @param {string[]} documentIds Ids from `uploadDocuments`.
 * @param {object} fields What the user checked, edited and answered.
 * @param {{allowDuplicate?: boolean}} [options] true after the user chose "Save anyway".
 * @returns {Promise<object>} The new product.
 */
export function confirmUpload(documentIds, fields, { allowDuplicate = false } = {}) {
  return apiFetch(`/documents/confirm${duplicateQuery(allowDuplicate)}`, {
    method: "POST",
    json: { document_ids: documentIds, product: fields },
  });
}

/**
 * Adds documents to an existing product (e.g. a guarantee slip found later).
 *
 * @param {string} productId
 * @param {File[]} files
 * @returns {Promise<{documents: object[], suggestions: object, error: string|null}>}
 *   `suggestions` = values for fields the product doesn't have yet; not applied.
 */
export function attachDocuments(productId, files) {
  return apiFetch(`/products/${productId}/documents`, { method: "POST", body: filesForm(files) });
}

/**
 * Link to open the original file. The browser sends the session cookie, so
 * the backend can check that the file belongs to this user.
 *
 * @param {string} documentId
 */
export function documentFileUrl(documentId) {
  return `${API_URL}/documents/${documentId}/file`;
}

/**
 * Asks a question about the user's purchases. The backend searches only this
 * user's documents and answers from them, with [S1]-style citations.
 *
 * @param {string} question
 * @returns {Promise<{answer: string, found: boolean, sources: {id: string, kind: "document"|"product",
 *   product_id: string|null, product_name: string|null, document_id: string|null,
 *   filename: string|null, snippet: string}[]}>}
 */
export function askQuestion(question) {
  return apiFetch("/ask", { method: "POST", json: { question } });
}

/**
 * Adds a cover to a product, e.g. this year's car insurance or a compressor cover.
 * Give `years` (from the purchase date or `start_date`) or an exact `end_date`.
 *
 * @param {string} productId
 * @param {{kind: string, name?: string, provider?: string, policy_number?: string,
 *   start_date?: string, years?: string, end_date?: string, premium?: string}} cover
 * @returns {Promise<object>} The product with all its covers.
 */
export function addCover(productId, cover) {
  return apiFetch(`/products/${productId}/covers`, { method: "POST", json: cover });
}

/**
 * Removes one cover (e.g. entered by mistake).
 *
 * @param {string} productId
 * @param {string} coverId
 * @returns {Promise<object>} The product with its remaining covers.
 */
export function deleteCover(productId, coverId) {
  return apiFetch(`/products/${productId}/covers/${coverId}`, { method: "DELETE" });
}

/**
 * The user's notifications (not dismissed): unread first, then newest.
 * Created daily by the backend worker from the YAML rules.
 *
 * @returns {Promise<{id: string, rule: string, message: string, due_date: string,
 *   is_read: boolean, product_id: string, product_name: string}[]>}
 */
export function listNotifications() {
  return apiFetch("/notifications");
}

/** @param {string} id Marks one notification as read. */
export function markNotificationRead(id) {
  return apiFetch(`/notifications/${id}/read`, { method: "POST" });
}

/** Marks all of the user's notifications as read. */
export function markAllNotificationsRead() {
  return apiFetch("/notifications/read-all", { method: "POST" });
}

/** @param {string} id Hides one notification for good (the worker won't recreate it). */
export function dismissNotification(id) {
  return apiFetch(`/notifications/${id}/dismiss`, { method: "POST" });
}

/**
 * The user's personal access tokens for AI assistants (the tokens themselves are never returned).
 *
 * @returns {Promise<{id: string, name: string, prefix: string, created_at: string,
 *   last_used_at: string|null}[]>}
 */
export function listTokens() {
  return apiFetch("/tokens");
}

/**
 * Creates a token. The response is the only time the token itself is shown.
 *
 * @param {string} name A label, e.g. "Claude Desktop".
 * @returns {Promise<{id: string, name: string, prefix: string, token: string}>}
 */
export function createToken(name) {
  return apiFetch("/tokens", { method: "POST", json: { name } });
}

/** @param {string} id Revokes a token: the AI assistant using it loses access at once. */
export function revokeToken(id) {
  return apiFetch(`/tokens/${id}`, { method: "DELETE" });
}

/** Full URL of the MCP endpoint, e.g. https://memoory.duckdns.org/api/mcp. */
export function mcpUrl() {
  return new URL(`${API_URL}/mcp`, window.location.origin).href;
}
