import { useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useApi } from "../lib/context";
import { ApiError } from "../lib/api";
import { ago, seconds } from "../lib/format";
import { Card, ErrorBox, StatusBadge } from "../components/ui";

const MAX = 500;
const TAGS: Record<string, string> = {
  sales: "Sales",
  customers: "Customers",
  returns: "Returns",
  dates: "Time",
  unanswerable: "Things it can't answer",
};

export default function AskPage() {
  const api = useApi();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [params] = useSearchParams();
  const [question, setQuestion] = useState(params.get("q") ?? "");

  const catalog = useQuery({ queryKey: ["catalog"], queryFn: api.catalog, staleTime: Infinity });
  const recent = useQuery({ queryKey: ["runs"], queryFn: api.myRuns });

  const ask = useMutation({
    mutationFn: (q: string) => api.ask(q),
    onSuccess: (run) => {
      void queryClient.invalidateQueries({ queryKey: ["runs"] });
      navigate(`/runs/${run.run_id}`);
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const q = question.trim();
    if (q && !ask.isPending) ask.mutate(q);
  };

  const limitHit = ask.error instanceof ApiError && ask.error.status === 429;

  return (
    <div className="page ask-page">
      <section className="ask-hero">
        <h1>Ask a question</h1>
        <p className="muted">Sales, customers, products and returns, from December 2009 to December 2011.</p>
        <form className="ask-form" onSubmit={submit}>
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value.slice(0, MAX))}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) submit(e);
            }}
            placeholder="For example: which 10 customers spent the most in 2011?"
            rows={3}
            aria-label="Your question"
            autoFocus
          />
          <div className="ask-row">
            <span className="muted small-text">
              {question.length}/{MAX} · Enter to ask, Shift+Enter for a new line
            </span>
            <button className="btn" type="submit" disabled={!question.trim() || ask.isPending}>
              {ask.isPending ? "Sending…" : "Ask"}
            </button>
          </div>
        </form>
        {ask.error && (
          <ErrorBox
            error={limitHit ? new Error(`${ask.error.message}. Your earlier answers are in History.`) : ask.error}
          />
        )}
      </section>

      <div className="ask-grid">
        <Card title="Example questions">
          {catalog.isLoading && <p className="muted">Loading examples…</p>}
          {catalog.error && <ErrorBox error={catalog.error} onRetry={() => catalog.refetch()} />}
          {catalog.data && (
            <div className="example-groups">
              {Object.entries(TAGS).map(([tag, label]) =>
                catalog.data.examples[tag]?.length ? (
                  <div key={tag} className="examples">
                    <h3>{label}</h3>
                    <ul className="example-list">
                      {catalog.data.examples[tag].slice(0, 4).map((q) => (
                        <li key={q}>
                          <button className="example" onClick={() => setQuestion(q)}>
                            {q}
                          </button>
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null,
              )}
            </div>
          )}
        </Card>

        <Card
          title="Recent"
          actions={
            <Link to="/history" className="link">
              All
            </Link>
          }
        >
          {recent.isLoading && <p className="muted">Loading…</p>}
          {recent.error && <ErrorBox error={recent.error} onRetry={() => recent.refetch()} />}
          {recent.data && recent.data.runs.length === 0 && (
            <p className="muted">Nothing yet. Your questions and answers will appear here.</p>
          )}
          <ul className="run-list">
            {recent.data?.runs.slice(0, 6).map((r) => (
              <li key={r.run_id}>
                <Link to={`/runs/${r.run_id}`} className="run-item">
                  <span className="run-q">{r.question}</span>
                  <span className="run-meta">
                    <StatusBadge status={r.status} />
                    <span className="muted">
                      {ago(r.created_at)}
                      {r.seconds ? ` · ${seconds(r.seconds)}` : ""}
                    </span>
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </Card>
      </div>
    </div>
  );
}
