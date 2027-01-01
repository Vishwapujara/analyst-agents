export function seconds(s: number | null | undefined): string {
  if (s === null || s === undefined || Number.isNaN(s)) return "–";
  if (s < 1) return `${Math.round(s * 1000)} ms`;
  if (s < 60) return `${s < 10 ? s.toFixed(1) : Math.round(s)} s`;
  const m = Math.floor(s / 60);
  return `${m} min ${Math.round(s - m * 60)} s`;
}

export function ago(epochSeconds: number | undefined, now: number = Date.now() / 1000): string {
  if (!epochSeconds) return "";
  const d = Math.max(0, now - epochSeconds);
  if (d < 45) return "just now";
  if (d < 3600) return `${Math.round(d / 60)} min ago`;
  if (d < 86400) return `${Math.round(d / 3600)} h ago`;
  if (d < 7 * 86400) return `${Math.round(d / 86400)} d ago`;
  return new Date(epochSeconds * 1000).toLocaleDateString();
}

export function number(n: number | null | undefined): string {
  return n === null || n === undefined ? "–" : n.toLocaleString("en-US");
}

export function statusLabel(status: string): string {
  return (
    { queued: "Queued", running: "Running", done: "Answered", cant_answer: "Can't answer", failed: "Failed" }[
      status
    ] ?? status
  );
}

// A model ID without its provider prefix: "groq/openai/gpt-oss-120b" -> "gpt-oss-120b (groq)"
export function model(id: string): string {
  const parts = id.split("/");
  return parts.length > 1 ? `${parts[parts.length - 1]} (${parts[0]})` : id;
}
