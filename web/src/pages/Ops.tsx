import { useState } from "react";
import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { useApi } from "../lib/context";
import { failed, type Ops } from "../lib/api";
import { ago, number, seconds } from "../lib/format";
import { BreakdownBar, Card, ErrorBox, Spinner, Stat, StatusBadge } from "../components/ui";
import { External } from "../components/icons";

function Unavailable({ what, error }: { what: string; error: string }) {
  return <p className="muted small-text">Couldn't read {what}: {error}</p>;
}

export default function OpsPage() {
  const api = useApi();
  const ops = useQuery({ queryKey: ["ops"], queryFn: api.ops, refetchInterval: 30_000 });
  const [onlyProblems, setOnlyProblems] = useState(false);

  if (ops.isLoading) return <div className="center-page"><Spinner label="Checking the system…" /></div>;
  if (ops.error) return <div className="page"><ErrorBox error={ops.error} onRetry={() => ops.refetch()} /></div>;
  const o = ops.data!;

  return (
    <div className="page ops-page">
      <div className="page-head">
        <div>
          <h1>Ops <span className="env-tag">{o.env}</span></h1>
          <p className="muted">
            Checked {ago(Date.parse(o.checked_at) / 1000)} · refreshes every 30 s ·{" "}
            <a className="link" href={o.links.dashboard} target="_blank" rel="noreferrer noopener">
              CloudWatch dashboard <External />
            </a>
          </p>
        </div>
        <button className="btn ghost small" onClick={() => ops.refetch()} disabled={ops.isFetching}>
          {ops.isFetching ? "Refreshing…" : "Refresh"}
        </button>
      </div>

      <Health o={o} />

      <div className="two-col">
        <Alarms o={o} />
        <Release o={o} />
      </div>

      <Runs o={o} onlyProblems={onlyProblems} setOnlyProblems={setOnlyProblems} />
    </div>
  );
}

function Health({ o }: { o: Ops }) {
  const firing = failed(o.alarms) ? null : o.alarms.filter((a) => a.state === "ALARM").length;
  const stats = failed(o.runs) ? null : o.runs.stats;
  const succeeded = stats ? (stats.by_status.done ?? 0) + (stats.by_status.cant_answer ?? 0) : 0;
  const finished = stats ? succeeded + (stats.by_status.failed ?? 0) : 0;
  const ev = failed(o.latest_eval) ? null : o.latest_eval;
  return (
    <div className="stats">
      <Stat
        label="Alarms"
        value={firing === null ? "?" : firing === 0 ? "All OK" : `${firing} firing`}
        tone={firing ? "bad" : firing === 0 ? "good" : undefined}
      />
      <Stat
        label="Success, last 24 h"
        value={finished ? `${Math.round((succeeded / finished) * 100)}%` : "–"}
        hint={stats ? `${succeeded} of ${finished} finished runs` : undefined}
        tone={finished && succeeded < finished ? "warn" : finished ? "good" : undefined}
      />
      <Stat label="Time p50 / p95" value={stats ? `${seconds(stats.p50_s)} / ${seconds(stats.p95_s)}` : "–"} />
      <Stat
        label="Queue"
        value={failed(o.queue) ? "?" : `${o.queue.waiting} waiting`}
        hint={failed(o.queue) ? undefined : `${o.queue.in_flight} in progress`}
      />
      <Stat
        label="Dead-letter queue"
        value={failed(o.dead_letter) ? "?" : number(o.dead_letter.waiting)}
        tone={!failed(o.dead_letter) && o.dead_letter.waiting > 0 ? "bad" : "good"}
        hint="messages that failed 3 times"
      />
      <Stat
        label="Accuracy gate"
        value={ev ? `${ev.correct}/${ev.total}` : "–"}
        hint={ev ? `${ago(Date.parse(ev.at) / 1000)} · ${ev.release ?? ""}` : "no evaluation in 3 days"}
        tone={ev ? (ev.correct === ev.total ? "good" : "bad") : undefined}
      />
      <Stat label="Tokens, last 24 h" value={stats ? number(stats.tokens) : "–"} hint={stats ? `${stats.cache_hits} cache hits` : undefined} />
    </div>
  );
}

function Alarms({ o }: { o: Ops }) {
  return (
    <Card title="Alarms">
      {failed(o.alarms) ? (
        <Unavailable what="alarms" error={o.alarms.error} />
      ) : (
        <ul className="alarms">
          {o.alarms.map((a) => (
            <li key={a.name} className={`alarm alarm-${a.state.toLowerCase()}`}>
              <span className="alarm-dot" aria-hidden />
              <div>
                <div className="alarm-name">{a.name}</div>
                {a.state !== "OK" && <div className="muted small-text">{a.reason}</div>}
              </div>
              <span className="muted small-text">{a.state === "INSUFFICIENT_DATA" ? "no data" : a.state}</span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function Release({ o }: { o: Ops }) {
  const ev = failed(o.latest_eval) ? null : o.latest_eval;
  return (
    <Card title="Release">
      {failed(o.live) ? (
        <Unavailable what="the live version" error={o.live.error} />
      ) : (
        <dl className="facts">
          <div><dt>Live version</dt><dd>v{o.live.version}</dd></div>
          <div><dt>Image</dt><dd className="mono">{o.live.release}</dd></div>
          <div>
            <dt>Canary</dt>
            <dd>{o.live.canary.length ? o.live.canary.map((c) => `v${c.version} at ${c.share}%`).join(", ") : "none running"}</dd>
          </div>
        </dl>
      )}
      <h3 className="sub-title">Latest evaluation</h3>
      {failed(o.latest_eval) ? (
        <Unavailable what="the evaluation" error={o.latest_eval.error} />
      ) : !ev ? (
        <p className="muted">None in the last 3 days.</p>
      ) : (
        <>
          <p>
            <strong>{ev.correct} of {ev.total}</strong> correct ({Math.round(ev.accuracy * 100)}%) on release{" "}
            <span className="mono">{ev.release}</span>, {ago(Date.parse(ev.at) / 1000)}.
          </p>
          {ev.misses.length > 0 && (
            <ul className="plain">
              {ev.misses.map((m) => (
                <li key={m.id}><span className="mono">{m.id}</span>: <span className="muted">{m.detail}</span></li>
              ))}
            </ul>
          )}
        </>
      )}
    </Card>
  );
}

function Runs({ o, onlyProblems, setOnlyProblems }: { o: Ops; onlyProblems: boolean; setOnlyProblems: (v: boolean) => void }) {
  if (failed(o.runs)) return <Card title="Runs, last 24 h"><Unavailable what="runs" error={o.runs.error} /></Card>;
  const { rows, stats } = o.runs;
  const shown = onlyProblems ? rows.filter((r) => r.status === "failed" || (r.attempt ?? 1) > 1) : rows;
  return (
    <Card
      title={`Runs, last 24 h (${stats.total})`}
      actions={
        <label className="toggle">
          <input type="checkbox" checked={onlyProblems} onChange={(e) => setOnlyProblems(e.target.checked)} />
          Failures and retries only
        </label>
      }
    >
      {Object.keys(stats.mean_share).length > 0 && (
        <>
          <h3 className="sub-title">Average time breakdown</h3>
          <BreakdownBar share={stats.mean_share} />
        </>
      )}
      <div className="table-wrap">
        <table className="ops-table">
          <thead>
            <tr>
              <th>When</th><th>Who</th><th>Question</th><th>Outcome</th><th>Time</th><th>Tokens</th><th>Trace</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r) => (
              <tr key={r.run_id} className={r.status === "failed" ? "row-bad" : ""}>
                <td className="nowrap muted">{ago(r.created_at)}</td>
                <td className="muted">{r.owner_email || "script"}</td>
                <td>
                  <Link to={`/runs/${r.run_id}`} className="link">{r.question}</Link>
                  {r.status === "failed" && r.reason && <div className="bad-text small-text">{r.reason}</div>}
                  {(r.attempt ?? 1) > 1 && <div className="muted small-text">attempt {r.attempt}</div>}
                </td>
                <td><StatusBadge status={r.finished ? r.status : "running"} /></td>
                <td className="nowrap">{seconds(r.seconds)}</td>
                <td className="nowrap">{number(r.tokens)}</td>
                <td>{r.trace_url ? <a className="link" href={r.trace_url} target="_blank" rel="noreferrer noopener">View</a> : ""}</td>
              </tr>
            ))}
            {shown.length === 0 && (
              <tr><td colSpan={7} className="muted">{onlyProblems ? "No failures or retries. " : "No runs in the last 24 hours."}</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
