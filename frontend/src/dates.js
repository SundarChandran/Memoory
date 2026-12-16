// Date helpers shared by the product card and the cover list.
// The API sends dates as "YYYY-MM-DD" with no time zone; we treat them as local days.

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
