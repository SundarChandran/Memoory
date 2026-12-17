import { useId } from "react";

// One lobe-y half of the brain; the other half is its mirror image.
const LOBES = [[26, 20, 7], [19.5, 26, 6.5], [17.5, 34, 6.5], [20, 41.5, 6], [26.5, 45, 6]];

/**
 * The Memoory mark: a brain (memory) in periwinkle on a pale tile.
 * Inline SVG, so it needs no extra request and scales to any size.
 * The same drawing is public/logo.svg (browser tab icon).
 *
 * @param {{size?: number, title?: string}} props
 *   size: width and height in px. title: text for screen readers; empty = decorative.
 */
export default function Logo({ size = 32, title = "" }) {
  // Several logos can be on one page; SVG ids must be unique per instance.
  const clipId = `brain-half-${useId().replace(/:/g, "")}`;

  /** Left half, clipped at the middle so the two halves leave a gap. */
  const half = (
    <g fill="#556bda" clipPath={`url(#${clipId})`}>
      {LOBES.map(([cx, cy, r]) => <circle key={`${cx}-${cy}`} cx={cx} cy={cy} r={r} />)}
      <rect x="22" y="18" width="12" height="30" />
    </g>
  );

  return (
    <svg viewBox="0 0 64 64" width={size} height={size} className="logo"
      role={title ? "img" : undefined} aria-hidden={title ? undefined : "true"}>
      {title && <title>{title}</title>}
      <defs>
        <clipPath id={clipId}><rect width="31" height="64" /></clipPath>
      </defs>
      <rect width="64" height="64" rx="16" fill="#f6faeb" />
      <g transform="translate(32 33) scale(0.8) translate(-32 -33)">
        {half}
        <g transform="translate(64 0) scale(-1 1)">{half}</g>
        {/* folds */}
        <path d="M31 27c-3 0-5 1-7 3M15 33c3 0 5 1 6 3M31 39c-3 0-5 1-6 4M33 27c3 0 5 1 7 3M49 33c-3 0-5 1-6 3M33 39c3 0 5 1 6 4"
          fill="none" stroke="#f6faeb" strokeWidth="2.4" strokeLinecap="round" />
      </g>
    </svg>
  );
}
