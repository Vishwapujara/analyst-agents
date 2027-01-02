// Small inline icons (no icon font: the CSP allows only this site's files).

const base = { width: 16, height: 16, viewBox: "0 0 16 16", fill: "none", "aria-hidden": true } as const;

export function Logo() {
  return (
    <svg className="brand-mark" width="18" height="18" viewBox="0 0 18 18" aria-hidden>
      <rect x="1" y="10" width="4" height="7" rx="1" fill="currentColor" opacity="0.35" />
      <rect x="7" y="6" width="4" height="11" rx="1" fill="currentColor" opacity="0.65" />
      <rect x="13" y="1" width="4" height="16" rx="1" fill="currentColor" />
    </svg>
  );
}

export function Sun() {
  return (
    <svg {...base} stroke="currentColor" strokeWidth="1.5" strokeLinecap="round">
      <circle cx="8" cy="8" r="3" />
      <path d="M8 1.5v1.5M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1 1M11.6 11.6l1 1M3.4 12.6l1-1M11.6 4.4l1-1" />
    </svg>
  );
}

export function Moon() {
  return (
    <svg {...base} stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round">
      <path d="M13.5 9.5A5.5 5.5 0 0 1 6.5 2.5a5.5 5.5 0 1 0 7 7Z" />
    </svg>
  );
}

export function External() {
  return (
    <svg width="11" height="11" viewBox="0 0 12 12" fill="none" aria-hidden stroke="currentColor" strokeWidth="1.4" strokeLinecap="round">
      <path d="M4.5 2H2v8h8V7.5M7 2h3v3M10 2 5.5 6.5" />
    </svg>
  );
}
