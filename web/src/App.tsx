import { useEffect, useState } from "react";
import { useAuth } from "react-oidc-context";
import { NavLink, Navigate, Route, Routes, useLocation } from "react-router";
import { isAdmin, logoutUrl } from "./lib/auth";
import { useConfig } from "./lib/context";
import AskPage from "./pages/Ask";
import RunPage from "./pages/Run";
import HistoryPage from "./pages/History";
import DataPage from "./pages/Data";
import OpsPage from "./pages/Ops";
import Landing from "./pages/Landing";
import { Spinner } from "./components/ui";
import { Logo, Moon, Sun } from "./components/icons";

type Theme = "light" | "dark";

function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(
    () =>
      (localStorage.getItem("theme") as Theme | null) ??
      (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"),
  );
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("theme", theme);
  }, [theme]);
  return [theme, () => setTheme((t) => (t === "dark" ? "light" : "dark"))];
}

export default function App() {
  const auth = useAuth();
  const config = useConfig();
  const location = useLocation();
  const [theme, toggleTheme] = useTheme();
  const admin = isAdmin(auth.user);

  if (auth.isLoading || auth.activeNavigator) {
    return (
      <div className="center-page">
        <Spinner label="Signing you in…" />
      </div>
    );
  }

  const signIn = () => {
    sessionStorage.setItem("returnTo", location.pathname + location.search);
    void auth.signinRedirect();
  };
  const signOut = async () => {
    await auth.removeUser();
    window.location.href = logoutUrl(config);
  };

  return (
    <div className="shell">
      <header className="topbar">
        <div className="topbar-inner">
        <NavLink to="/" className="brand">
          <Logo />
          Analyst Agents
          {config.env !== "prod" && <span className="env-tag">{config.env}</span>}
        </NavLink>
        {auth.isAuthenticated && (
          <nav className="nav">
            <NavLink to="/" end>
              Ask
            </NavLink>
            <NavLink to="/history">History</NavLink>
            <NavLink to="/data">What can I ask?</NavLink>
            {admin && <NavLink to="/ops">Ops</NavLink>}
          </nav>
        )}
        <div className="topbar-right">
          <button className="icon-btn" onClick={toggleTheme} aria-label="Switch light or dark mode" title="Theme">
            {theme === "dark" ? <Sun /> : <Moon />}
          </button>
          {auth.isAuthenticated ? (
            <div className="user">
              <span className="user-email" title={auth.user?.profile.email}>
                {auth.user?.profile.email}
              </span>
              <button className="btn ghost small" onClick={signOut}>
                Sign out
              </button>
            </div>
          ) : (
            <button className="btn small" onClick={signIn}>
              Sign in
            </button>
          )}
        </div>
        </div>
      </header>

      <main className="main">
        {auth.error && (
          <div className="banner error">
            Sign-in problem: {auth.error.message}.{" "}
            <button className="link" onClick={signIn}>
              Try again
            </button>
          </div>
        )}
        {!auth.isAuthenticated ? (
          <Landing onSignIn={signIn} />
        ) : (
          <Routes>
            <Route path="/" element={<AskPage />} />
            <Route path="/runs/:id" element={<RunPage />} />
            <Route path="/history" element={<HistoryPage />} />
            <Route path="/data" element={<DataPage />} />
            <Route path="/ops" element={admin ? <OpsPage /> : <Navigate to="/" replace />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        )}
      </main>

      <footer className="footer">
        <span>Sales data from December 2009 to December 2011.</span>
        <span>Every number is checked against the data before you see it.</span>
      </footer>
    </div>
  );
}
