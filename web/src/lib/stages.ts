// A run's stages, as the pipeline reports them (agents/pipeline.py), in order.
// The record holds only the current stage, so the timeline marks everything
// before it as done.

export interface Step {
  key: string;
  label: string;
  detail: string;
}

export const STEPS: Step[] = [
  { key: "queued", label: "Queued", detail: "Waiting to start" },
  { key: "classify", label: "Understanding", detail: "Working out what you're asking" },
  { key: "retrieve", label: "Finding data", detail: "Picking the right data" },
  { key: "plan", label: "Planning", detail: "Deciding how to calculate it" },
  { key: "analyze", label: "Calculating", detail: "Running the numbers" },
  { key: "review", label: "Checking", detail: "Double-checking the result" },
  { key: "write", label: "Writing up", detail: "Preparing your answer and report" },
];

const ORDER = STEPS.map((s) => s.key);

// Stage names that aren't steps of their own
const ALIAS: Record<string, string> = { starting: "classify", resume: "plan" };

export type StepState = "done" | "active" | "todo" | "failed";

export function stepStates(status: string, stage: string | undefined): StepState[] {
  if (status === "done") return STEPS.map(() => "done");
  const current = ALIAS[stage ?? ""] ?? stage ?? "queued";
  let index = ORDER.indexOf(current);
  if (index < 0) index = status === "queued" ? 0 : 1;
  return STEPS.map((_, i) => {
    if (i < index) return "done";
    if (i === index) return status === "failed" ? "failed" : "active";
    return "todo";
  });
}

export function progress(status: string, stage: string | undefined): number {
  if (status === "done" || status === "cant_answer") return 100;
  const states = stepStates(status, stage);
  const done = states.filter((s) => s === "done").length;
  return Math.round(((done + 0.5) / STEPS.length) * 100);
}

// Time breakdown categories (observability/tracing.py breakdown()), with labels and colors
export const PARTS: { key: string; label: string; color: string }[] = [
  { key: "queue", label: "Queue", color: "var(--c-queue)" },
  { key: "model", label: "Model", color: "var(--c-model)" },
  { key: "sandbox_startup", label: "Sandbox start", color: "var(--c-start)" },
  { key: "sandbox_work", label: "Sandbox work", color: "var(--c-work)" },
  { key: "retrieval", label: "Retrieval", color: "var(--c-retrieval)" },
  { key: "rule_checks", label: "Rule checks", color: "var(--c-rules)" },
  { key: "other", label: "Other", color: "var(--c-other)" },
];
