import type { ReactNode } from "react";
import { statusLabel } from "../lib/format";
import { PARTS } from "../lib/stages";
import { seconds } from "../lib/format";

export function Spinner({ label }: { label?: string }) {
  return (
    <span className="spinner-wrap" role="status">
      <span className="spinner" aria-hidden />
      {label && <span>{label}</span>}
    </span>
  );
}

export function StatusBadge({ status }: { status: string }) {
  return <span className={`badge badge-${status}`}>{statusLabel(status)}</span>;
}

export function ErrorBox({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const message = error instanceof Error ? error.message : String(error);
  return (
    <div className="banner error" role="alert">
      {message}
      {onRetry && (
        <button className="link" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <p className="empty-title">{title}</p>
      {children}
    </div>
  );
}

export function Card({ title, actions, children, className = "" }: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && (
        <div className="card-head">
          {title && <h2 className="card-title">{title}</h2>}
          {actions && <div className="card-actions">{actions}</div>}
        </div>
      )}
      {children}
    </section>
  );
}

// Where a run's time went: one bar, a segment per part, labelled below.
export function BreakdownBar({ share, ms }: { share: Record<string, number>; ms?: Record<string, number> }) {
  const parts = PARTS.filter((p) => (share[p.key] ?? 0) > 0);
  if (!parts.length) return null;
  return (
    <div className="breakdown">
      <div className="breakdown-bar" role="img" aria-label="Time breakdown">
        {parts.map((p) => (
          <span
            key={p.key}
            style={{ width: `${share[p.key]}%`, background: p.color }}
            title={`${p.label}: ${share[p.key].toFixed(1)}%${ms ? ` (${seconds((ms[p.key] ?? 0) / 1000)})` : ""}`}
          />
        ))}
      </div>
      <ul className="breakdown-legend">
        {parts.map((p) => (
          <li key={p.key}>
            <span className="swatch" style={{ background: p.color }} aria-hidden />
            <span className="legend-label">{p.label}</span>
            <span className="legend-value">
              {ms ? seconds((ms[p.key] ?? 0) / 1000) : ""} <span className="muted">{share[p.key].toFixed(0)}%</span>
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function Stat({ label, value, hint, tone }: { label: string; value: ReactNode; hint?: ReactNode; tone?: string }) {
  return (
    <div className={`stat ${tone ? `stat-${tone}` : ""}`}>
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      {hint && <div className="stat-hint">{hint}</div>}
    </div>
  );
}
