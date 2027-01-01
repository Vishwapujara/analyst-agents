import { useMemo, useState } from "react";
import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { useApi } from "../lib/context";
import { ago, seconds, statusLabel } from "../lib/format";
import { Card, Empty, ErrorBox, Spinner, StatusBadge } from "../components/ui";

const FILTERS = ["all", "done", "cant_answer", "failed", "running"] as const;

export default function HistoryPage() {
  const api = useApi();
  const runs = useQuery({
    queryKey: ["runs"],
    queryFn: api.myRuns,
    // keep refreshing while anything is still in progress
    refetchInterval: (q) => (q.state.data?.runs.some((r) => !r.finished) ? 4000 : false),
  });
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("all");
  const [text, setText] = useState("");

  const shown = useMemo(() => {
    const t = text.trim().toLowerCase();
    return (runs.data?.runs ?? []).filter(
      (r) =>
        (filter === "all" ||
          r.status === filter ||
          (filter === "running" && !r.finished)) &&
        (!t || r.question.toLowerCase().includes(t) || (r.sentence ?? "").toLowerCase().includes(t)),
    );
  }, [runs.data, filter, text]);

  return (
    <div className="page">
      <h1>History</h1>
      <p className="muted">Your last 30 questions. Each link works for you only.</p>
      <div className="toolbar">
        <input
          className="search"
          placeholder="Search questions and answers"
          value={text}
          onChange={(e) => setText(e.target.value)}
          aria-label="Search"
        />
        <div className="segmented" role="tablist">
          {FILTERS.map((f) => (
            <button key={f} className={f === filter ? "active" : ""} onClick={() => setFilter(f)} role="tab">
              {f === "all" ? "All" : f === "running" ? "In progress" : statusLabel(f)}
            </button>
          ))}
        </div>
      </div>
      <Card>
        {runs.isLoading && <Spinner label="Loading…" />}
        {runs.error && <ErrorBox error={runs.error} onRetry={() => runs.refetch()} />}
        {runs.data && shown.length === 0 && (
          <Empty title={runs.data.runs.length ? "No questions match." : "No questions yet."}>
            <Link to="/" className="link">Ask one</Link>
          </Empty>
        )}
        <ul className="history">
          {shown.map((r) => (
            <li key={r.run_id}>
              <Link to={`/runs/${r.run_id}`} className="history-item">
                <div className="history-main">
                  <span className="run-q">{r.question}</span>
                  <span className="history-answer muted">
                    {r.sentence ?? r.reason ?? (r.finished ? "" : r.message ?? "In progress…")}
                  </span>
                </div>
                <div className="history-side">
                  <StatusBadge status={r.finished ? r.status : "running"} />
                  <span className="muted small-text">
                    {ago(r.created_at)}
                    {r.seconds ? ` · ${seconds(r.seconds)}` : ""}
                    {r.cached_from ? " · cache" : ""}
                  </span>
                </div>
              </Link>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
