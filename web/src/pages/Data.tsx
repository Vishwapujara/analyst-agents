import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { useApi, useIsAdmin } from "../lib/context";
import { Card, ErrorBox, Spinner } from "../components/ui";

const pretty = (s: string) => s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

export default function DataPage() {
  const api = useApi();
  const admin = useIsAdmin();
  const catalog = useQuery({ queryKey: ["catalog"], queryFn: api.catalog, staleTime: Infinity });
  if (catalog.isLoading) return <div className="center-page"><Spinner label="Loading…" /></div>;
  if (catalog.error) return <div className="page"><ErrorBox error={catalog.error} onRetry={() => catalog.refetch()} /></div>;
  const c = catalog.data!;
  // coverage is {start, end, note} in data/dictionary.yaml; older catalogs had a plain string
  const cov = c.dataset.coverage as string | { start?: string; end?: string; note?: string } | undefined;
  const coverage = typeof cov === "string" ? cov : cov?.start && cov?.end ? `${cov.start} to ${cov.end}` : "";
  const coverageNote = typeof cov === "object" ? cov?.note : undefined;

  return (
    <div className="page data-page">
      <h1>What can I ask?</h1>
      <p className="lead">
        {c.dataset.description ?? c.dataset.name}
      </p>
      {(coverage || coverageNote) && (
        <p className="muted small-text data-coverage">
          {coverage && <>Covers {coverage}. </>}
          {coverageNote}
        </p>
      )}

      <div className="two-col">
        <Card title="Questions you can ask">
          {Object.entries(c.examples)
            .filter(([tag]) => tag !== "unanswerable")
            .map(([tag, qs]) => (
              <div key={tag} className="examples">
                <h3>{pretty(tag)}</h3>
                <ul className="plain">
                  {qs.map((q) => (
                    <li key={q}>
                      <Link to={`/?q=${encodeURIComponent(q)}`} className="link">{q}</Link>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
        </Card>

        <div className="stack">
          <Card title="What the data can't tell you">
            <p className="muted">Ask about these and you'll get an explanation instead of a guess.</p>
            <ul className="plain">
              {c.out_of_scope.map((o) => (
                <li key={o.topic}>
                  <strong>{pretty(o.topic)}:</strong> {o.reason}
                </li>
              ))}
            </ul>
          </Card>
          <Card title="How the numbers are counted">
            <dl className="defs">
              {c.definitions.filter((d) => admin || d.note).map((d) => (
                <div key={d.name}>
                  <dt>{pretty(d.name)}</dt>
                  <dd>
                    {admin && d.formula && <code>{d.formula}</code>}
                    {d.note && <p className="muted">{d.note}</p>}
                  </dd>
                </div>
              ))}
            </dl>
          </Card>
        </div>
      </div>

      {admin && (
      <Card title="Tables (admin)">
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th>Table</th><th>One row per</th><th>Used for</th></tr>
            </thead>
            <tbody>
              {c.tables.map((t) => (
                <tr key={t.name}>
                  <td className="mono">{t.name}</td>
                  <td>{t.grain}</td>
                  <td>{t.use_for}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      )}
    </div>
  );
}
