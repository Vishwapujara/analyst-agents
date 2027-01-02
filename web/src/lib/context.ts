import { createContext, useContext, useMemo } from "react";
import { useAuth } from "react-oidc-context";
import type { Config } from "./config";
import { makeApi } from "./api";
import { isAdmin } from "./auth";

export const ConfigContext = createContext<Config | null>(null);

export function useConfig(): Config {
  const c = useContext(ConfigContext);
  if (!c) throw new Error("no config");
  return c;
}

// Admins also see the technical side: run details, data tables, the Ops page
export function useIsAdmin(): boolean {
  return isAdmin(useAuth().user);
}

// The API client, sending the signed-in user's ID token (what the Cognito authorizer checks)
export function useApi() {
  const config = useConfig();
  const auth = useAuth();
  const token = auth.user?.id_token;
  return useMemo(() => makeApi(config.apiBaseUrl, () => token), [config.apiBaseUrl, token]);
}
