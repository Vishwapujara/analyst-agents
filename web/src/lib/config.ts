// The environment's settings, read at start-up from /config.json.
// One build serves dev and prod: infra/scripts/deploy_web.sh writes config.json
// next to it from Terraform's outputs, so the bundle itself holds no URLs or IDs.

export interface Config {
  env: string;
  region: string;
  apiBaseUrl: string; // e.g. https://abc.execute-api.us-east-1.amazonaws.com/v1
  userPoolId: string;
  clientId: string;
  authDomain: string; // e.g. analyst-agents-dev-3169.auth.us-east-1.amazoncognito.com
}

const REQUIRED: (keyof Config)[] = ["env", "region", "apiBaseUrl", "userPoolId", "clientId", "authDomain"];

export function parseConfig(raw: unknown): Config {
  if (typeof raw !== "object" || raw === null) throw new Error("config.json is not an object");
  const c = raw as Record<string, unknown>;
  const missing = REQUIRED.filter((k) => typeof c[k] !== "string");
  if (missing.length) throw new Error(`config.json is missing: ${missing.join(", ")}`);
  return { ...(c as unknown as Config), apiBaseUrl: (c.apiBaseUrl as string).replace(/\/+$/, "") };
}

export async function loadConfig(): Promise<Config> {
  const r = await fetch("/config.json", { cache: "no-store" });
  if (!r.ok) throw new Error(`could not load /config.json (${r.status})`);
  return parseConfig(await r.json());
}
