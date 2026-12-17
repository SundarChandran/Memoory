/**
 * The Memoory mark: an elephant (elephants never forget) holding a bill.
 * Inline SVG, so it needs no extra request and scales to any size.
 * The same drawing is public/logo.svg (browser tab icon).
 *
 * @param {{size?: number, title?: string}} props
 *   size: width and height in px. title: text for screen readers; empty = decorative.
 */
export default function Logo({ size = 32, title = "" }) {
  return (
    <svg viewBox="0 0 64 64" width={size} height={size} className="logo"
      role={title ? "img" : undefined} aria-hidden={title ? undefined : "true"}>
      {title && <title>{title}</title>}
      <rect width="64" height="64" rx="16" fill="#2f6f5e" />
      <circle cx="28" cy="25" r="14" fill="#fff" />
      {/* trunk curling round to hold the bill */}
      <path d="M17 31c-4 6-5 13-1 17 3 3 8 2 11-1" fill="none" stroke="#fff" strokeWidth="8"
        strokeLinecap="round" />
      <path d="M34 13c9-2 17 5 16 14-1 8-7 13-14 11-3-1-5-4-5-8z" fill="#9fd3bf" />
      <circle cx="21" cy="21" r="2.2" fill="#2f6f5e" />
      <path d="M30 41h18v13l-3-2-3 2-3-2-3 2-3-2-3 2z" fill="#f2b441" />
      <path d="M34 46h10M34 50h6" stroke="#2f6f5e" strokeWidth="2" strokeLinecap="round" />
    </svg>
  );
}
