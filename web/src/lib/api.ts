// The API's /web routes (services/api/web.py), called with the user's Cognito ID token.

export type Status = "queued" | "running" | "done" | "cant_answer" | "failed";

export interface RunSummary {
  run_id: string;
  question: string;
  status: Status;
  stage?: string;
  message?: string;
  reason?: string;
  sentence?: string;
  created_at?: number;
  updated_at?: number;
  cached_from?: string;
  attempt?: number;
  seconds?: number | null;
  finished: boolean;
}

export interface Breakdown {
  ms: Record<string, number>;
  share: Record<string, number>;
}

export interface RunDetail extends RunSummary {
  used?: { seconds?: number; tokens?: number; model_calls?: number; code_runs?: number };
  models?: Record<string, string>;
  release?: string;
  breakdown?: Breakdown;
  resumed_from?: string;
  trace_id?: string;
  trace_url?: string;
  owner_email?: string;
  has_report: boolean;
  report_files?: string[];
}

export interface Report {
  run_id: string;
  markdown: string;
  files: Record<string, string>;
}

export interface Catalog {
  dataset: { name: string; source?: string; description?: string; coverage?: unknown; currency?: string };
  tables: { name: string; grain?: string; use_for?: string }[];
  definitions: { name: string; formula?: string; note?: string }[];
  out_of_scope: { topic: string; reason?: string }[];
  examples: Record<string, string[]>;
}

export interface OpsRun extends RunSummary {
  owner_email?: string;
  tokens?: number;
  model_calls?: number;
  share?: Record<string, number>;
  trace_url?: string;
}

type Maybe<T> = T | { error: string };

export interface Ops {
  env: string;
  region: string;
  checked_at: string;
  alarms: Maybe<{ name: string; state: string; reason: string; since: string | null }[]>;
  queue: Maybe<{ waiting: number; in_flight: number }>;
  dead_letter: Maybe<{ waiting: number; in_flight: number }>;
  live: Maybe<{ version: string; release: string; canary: { version: string; share: number }[] }>;
  latest_eval: Maybe<{
    accuracy: number;
    correct: number;
    total: number;
    release?: string;
    at: string;
    misses: { id: string; detail: string }[];
  } | null>;
  runs: Maybe<{
    rows: OpsRun[];
    stats: {
      total: number;
      by_status: Record<string, number>;
      p50_s: number | null;
      p95_s: number | null;
      tokens: number;
      cache_hits: number;
      mean_share: Record<string, number>;
    };
  }>;
  links: { dashboard: string };
}

export function failed<T>(v: Maybe<T>): v is { error: string } {
  return typeof v === "object" && v !== null && "error" in (v as object);
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export type GetToken = () => string | undefined;

export function makeApi(baseUrl: string, getToken: GetToken) {
  async function call<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
    const token = getToken();
    if (!token) throw new ApiError(401, "Your session has ended. Sign in again.");
    let r: Response;
    try {
      r = await fetch(`${baseUrl}/web/${path}`, {
        method,
        headers: { Authorization: token, ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
    } catch {
      throw new ApiError(0, "Can't reach the service. Check your connection and try again.");
    }
    let data: Record<string, unknown> = {};
    try {
      data = await r.json();
    } catch {
      /* an empty or non-JSON body: the status says enough */
    }
    if (!r.ok) {
      const message =
        (typeof data.error === "string" && data.error) ||
        (typeof data.message === "string" && data.message) ||
        (r.status === 401 ? "Your session has ended. Sign in again." : `The service answered ${r.status}.`);
      throw new ApiError(r.status, message);
    }
    return data as T;
  }

  return {
    myRuns: () => call<{ runs: RunSummary[] }>("GET", "runs"),
    ask: (question: string) => call<RunSummary & { cached?: boolean }>("POST", "runs", { question }),
    run: (id: string) => call<RunDetail>("GET", `runs/${encodeURIComponent(id)}`),
    report: (id: string) => call<Report>("GET", `runs/${encodeURIComponent(id)}/report`),
    catalog: () => call<Catalog>("GET", "catalog"),
    ops: () => call<Ops>("GET", "ops"),
  };
}

export type Api = ReturnType<typeof makeApi>;
