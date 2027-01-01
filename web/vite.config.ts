import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Local development: `API_PROXY=<dev api base url> npm run dev` serves the app on
// http://localhost:5173 (a callback URL the Cognito client allows). The API accepts
// browser calls only from the deployed site (CORS), so here the dev server forwards
// /api/* to it instead. public/config.json (git-ignored, from
// infra/scripts/web_config.sh dev --local) sets apiBaseUrl to "/api".
const target = process.env.API_PROXY;

export default defineConfig({
  plugins: [react()],
  build: { sourcemap: false, chunkSizeWarningLimit: 700 },
  server: target
    ? { proxy: { "/api": { target, changeOrigin: true, rewrite: (p) => p.replace(/^\/api/, "") } } }
    : undefined,
  test: { environment: "node", include: ["src/**/*.test.ts"] },
});
