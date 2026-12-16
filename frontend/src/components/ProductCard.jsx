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
 * One product in the list: name, cover dates, warnings and the Replace action.
 *
 * @param {{product: object, onReplace: (id: string) => void}} props
 */
export default function ProductCard({ product, onReplace }) {
  const { warranty_end_date: warrantyEnd } = product;
  // Same 30-day window the notifications will use later.
  const days = warrantyEnd ? daysUntil(warrantyEnd) : null;
  const expiringSoon = product.status === "active" && days !== null && days >= 0 && days <= 30;
  const subtitle = [product.brand, product.model].filter(Boolean).join(" ");

  return (
    <li className="card">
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
      {product.status !== "replaced" && (
        <button type="button" onClick={() => onReplace(product.id)}>Mark replaced</button>
      )}
    </li>
  );
}
