import { createContext, useContext, useMemo } from "react";
import { useAuth } from "react-oidc-context";
import type { Config } from "./config";
import { makeApi } from "./api";

export const ConfigContext = createContext<Config | null>(null);

export function useConfig(): Config {
  const c = useContext(ConfigContext);
  if (!c) throw new Error("no config");
  return c;
}

// The API client, sending the signed-in user's ID token (what the Cognito authorizer checks)
export function useApi() {
  const config = useConfig();
  const auth = useAuth();
  const token = auth.user?.id_token;
  return useMemo(() => makeApi(config.apiBaseUrl, () => token), [config.apiBaseUrl, token]);
}
