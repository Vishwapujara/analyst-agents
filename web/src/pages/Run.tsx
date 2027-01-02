import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { useApi } from "../lib/context";
import type { Report, RunDetail } from "../lib/api";
import { ago, model, number, seconds } from "../lib/format";
import { download, dropAnswer, resolveFiles, splitTitle } from "../lib/report";
import { STEPS, progress, stepStates } from "../lib/stages";
import { useIsAdmin } from "../lib/context";
import { External } from "../components/icons";
import { BreakdownBar, Card, ErrorBox, Spinner, StatusBadge } from "../components/ui";

function useElapsed(since: number | undefined, running: boolean): number {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(t);
  }, [running]);
  return since ? Math.max(0, now - since) : 0;
}

export default function RunPage() {
  const { id = "" } = useParams();
  const api = useApi();
  const admin = useIsAdmin();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const run = useQuery({
    queryKey: ["run", id],
    queryFn: () => api.run(id),
    refetchInterval: (q) => (q.state.data?.finished ? false : 2000),
  });
  const r = run.data;
  const report = useQuery({
    queryKey: ["report", id],
    queryFn: () => api.report(id),
    enabled: !!r?.has_report,
    staleTime: 50 * 60 * 1000, // the file links last an hour
  });
  useEffect(() => {
    if (r?.finished) void queryClient.invalidateQueries({ queryKey: ["runs"] });
  }, [r?.finished, queryClient]);

  const again = useMutation({
    mutationFn: (q: string) => api.ask(q),
    onSuccess: (x) => navigate(`/runs/${x.run_id}`),
  });

  const elapsed = useElapsed(r?.created_at, !!r && !r.finished);
  const [copied, setCopied] = useState(false);

  if (run.isLoading) return <div className="center-page"><Spinner label="Loading…" /></div>;
  if (run.error) {
    return (
      <div className="page">
        <ErrorBox error={run.error} onRetry={() => run.refetch()} />
        <Link to="/" className="link">Back to Ask</Link>
      </div>
    );
  }
  if (!r) return null;

  const copyLink = async () => {
    await navigator.clipboard.writeText(window.location.href);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="page run-page">
      <div className="run-head">
        <Link to="/history" className="link small-text">← History</Link>
        <h1 className="run-question">{r.question}</h1>
        <div className="run-sub">
          <StatusBadge status={r.status} />
          <span className="muted">
            asked {ago(r.created_at)}
            {r.finished && r.seconds ? ` · answered in ${seconds(r.seconds)}` : ""}
            {r.owner_email ? ` · by ${r.owner_email}` : ""}
          </span>
          <span className="spacer" />
          <button className="btn ghost small" onClick={copyLink}>{copied ? "Link copied" : "Copy link"}</button>
        </div>
      </div>

      {!r.finished && <InProgress r={r} elapsed={elapsed} />}

      {r.status === "done" && (
        <>
          <Card className="answer">
            <p className="answer-label">Answer</p>
            <p className="answer-text">{r.sentence ?? "Done. See the report below."}</p>
            <div className="answer-notes">
              {r.cached_from && <span className="note">This question was asked before, so the saved answer was used.</span>}
              {admin && r.resumed_from && <span className="note">Resumed after an interruption, from the “{r.resumed_from}” checkpoint.</span>}
              {admin && (r.attempt ?? 1) > 1 && <span className="note">Attempt {r.attempt}</span>}
            </div>
          </Card>
          {r.has_report && <ReportView id={id} report={report} />}
        </>
      )}

      {r.status === "cant_answer" && (
        <Card className="refusal">
          <p className="answer-label">This question can't be answered from the data</p>
          <p className="answer-text">{r.reason ?? r.message}</p>
          <p className="muted">
            Rather than guess, it tells you when the data can't answer a question. See <Link to="/data" className="link">what you can ask</Link>,
            or try rephrasing it.
          </p>
        </Card>
      )}

      {r.status === "failed" && (
        <Card className="failure">
          <p className="answer-label">This run didn't finish</p>
          <p className="answer-text">{r.reason ?? r.message ?? "Something went wrong."}</p>
          <p className="muted">
            We tried a few times before stopping. Asking again usually works.
          </p>
          <button className="btn" onClick={() => again.mutate(r.question)} disabled={again.isPending}>
            {again.isPending ? "Starting…" : "Ask again"}
          </button>
          {again.error && <ErrorBox error={again.error} />}
        </Card>
      )}

      {r.finished && admin && <Details r={r} />}
    </div>
  );
}

function InProgress({ r, elapsed }: { r: RunDetail; elapsed: number }) {
  const states = stepStates(r.status, r.stage);
  return (
    <Card className="progress-card">
      <div className="progress-top">
        <Spinner />
        <strong>{r.message ? r.message.charAt(0).toUpperCase() + r.message.slice(1) : "Working…"}</strong>
        <span className="spacer" />
        <span className="muted mono">{seconds(elapsed)}</span>
      </div>
      <div className="progress-bar" aria-hidden>
        <span style={{ width: `${progress(r.status, r.stage)}%` }} />
      </div>
      <ol className="steps">
        {STEPS.map((s, i) => (
          <li key={s.key} className={`step step-${states[i]}`}>
            <span className="step-dot" aria-hidden />
            <div>
              <div className="step-label">{s.label}</div>
              <div className="step-detail">{s.detail}</div>
            </div>
          </li>
        ))}
      </ol>
      {(r.attempt ?? 1) > 1 && (
        <p className="muted small-text">
          This took a little longer than usual: it was interrupted and picked up where it left off.
        </p>
      )}
      <p className="muted small-text">Most questions take under a minute. You can leave this page; your answer will be waiting in History.</p>
    </Card>
  );
}

function ReportView({ id, report }: { id: string; report: UseQueryResult<Report> }) {
  if (report.isLoading) return <Card><Spinner label="Loading the report…" /></Card>;
  if (report.error) return <ErrorBox error={report.error} onRetry={() => report.refetch()} />;
  if (!report.data) return null;
  // The answer is already shown above the report, so its first paragraph is dropped here
  const body = dropAnswer(splitTitle(resolveFiles(report.data.markdown, report.data.files)).body);
  return (
    <Card
      title="Report"
      actions={
        <button className="btn ghost small" onClick={() => download(`${id}.md`, report.data!.markdown)}>
          Download .md
        </button>
      }
    >
      <article className="report">
        <Markdown
          remarkPlugins={[remarkGfm]}
          components={{
            table: ({ children }) => (
              <div className="table-wrap">
                <table>{children}</table>
              </div>
            ),
            img: ({ src, alt }) => <img src={typeof src === "string" ? src : undefined} alt={alt ?? ""} loading="lazy" />,
            a: ({ href, children }) => (
              <a href={href} target="_blank" rel="noreferrer noopener">
                {children}
              </a>
            ),
          }}
        >
          {body}
        </Markdown>
      </article>
    </Card>
  );
}

function Details({ r }: { r: RunDetail }) {
  const models = Object.entries(r.models ?? {});
  return (
    <Card title="Run details (admin)" className="details">
      {r.breakdown?.share && Object.keys(r.breakdown.share).length > 0 && (
        <>
          <h3 className="sub-title">Where the time went</h3>
          <BreakdownBar share={r.breakdown.share} ms={r.breakdown.ms} />
        </>
      )}
      <dl className="facts">
        <div><dt>Total time</dt><dd>{seconds(r.used?.seconds ?? r.seconds)}</dd></div>
        <div><dt>Model calls</dt><dd>{number(r.used?.model_calls)}</dd></div>
        <div><dt>Tokens</dt><dd>{number(r.used?.tokens)}</dd></div>
        <div><dt>Code runs</dt><dd>{number(r.used?.code_runs)}</dd></div>
        {r.release && <div><dt>Release</dt><dd className="mono">{r.release}</dd></div>}
        <div><dt>Run ID</dt><dd className="mono">{r.run_id}</dd></div>
      </dl>
      {models.length > 0 && (
        <>
          <h3 className="sub-title">Models</h3>
          <ul className="models">
            {models.map(([agent, m]) => (
              <li key={agent}><span className="muted">{agent}</span> {model(m)}</li>
            ))}
          </ul>
        </>
      )}
      {r.trace_url && (
        <a className="link" href={r.trace_url} target="_blank" rel="noreferrer noopener">
          Open this run's trace in CloudWatch <External />
        </a>
      )}
    </Card>
  );
}
