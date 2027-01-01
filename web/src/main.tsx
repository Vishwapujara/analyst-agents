import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { AuthProvider } from "react-oidc-context";
import { BrowserRouter } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./App";
import { loadConfig } from "./lib/config";
import { oidcSettings } from "./lib/auth";
import { ConfigContext } from "./lib/context";
import "./index.css";

const root = createRoot(document.getElementById("root")!);

const queries = new QueryClient({
  defaultOptions: {
    queries: {
      retry: (count, error) => count < 2 && !("status" in error && [401, 403, 404].includes(error.status as number)),
      refetchOnWindowFocus: false,
    },
  },
});

loadConfig()
  .then((config) => {
    root.render(
      <StrictMode>
        <ConfigContext.Provider value={config}>
          <AuthProvider {...oidcSettings(config)}>
            <QueryClientProvider client={queries}>
              <BrowserRouter>
                <App />
              </BrowserRouter>
            </QueryClientProvider>
          </AuthProvider>
        </ConfigContext.Provider>
      </StrictMode>,
    );
  })
  .catch((e: Error) => {
    root.render(
      <div className="fatal">
        <h1>analyst-agents</h1>
        <p>The app couldn't start: {e.message}</p>
      </div>,
    );
  });
