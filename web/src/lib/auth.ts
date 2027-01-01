import type { AuthProviderProps } from "react-oidc-context";
import { WebStorageStateStore, type User } from "oidc-client-ts";
import type { Config } from "./config";

// Cognito's hosted sign-in page, OAuth 2.0 authorization code + PKCE (no client secret).
export function oidcSettings(c: Config): AuthProviderProps {
  const here = `${window.location.origin}/`;
  return {
    authority: `https://cognito-idp.${c.region}.amazonaws.com/${c.userPoolId}`,
    client_id: c.clientId,
    redirect_uri: here,
    post_logout_redirect_uri: here,
    response_type: "code",
    scope: "openid email profile",
    automaticSilentRenew: true,
    // sessionStorage: the session ends with the tab, and other sites' scripts can't read it
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
    onSigninCallback: () => {
      // drop ?code=...&state=... from the address bar, back to the page the user was on
      const back = sessionStorage.getItem("returnTo") || "/";
      sessionStorage.removeItem("returnTo");
      window.history.replaceState({}, document.title, back);
    },
  };
}

// Cognito's sign-out isn't the standard OIDC end-session endpoint: it's /logout.
export function logoutUrl(c: Config): string {
  const back = encodeURIComponent(`${window.location.origin}/`);
  return `https://${c.authDomain}/logout?client_id=${c.clientId}&logout_uri=${back}`;
}

export function isAdmin(user: User | null | undefined): boolean {
  const groups = user?.profile?.["cognito:groups"];
  return Array.isArray(groups) && groups.includes("admins");
}
