// The Lovable config wrapper already registers TanStack devtools, tanstackStart,
// viteReact, tailwindcss, tsConfigPaths, nitro, VITE_* injection, the @ alias,
// dedupe and the error loggers. Adding any of them again breaks the app.
import { defineConfig } from "@lovable.dev/vite-tanstack-config";

// The FastAPI backend the dev server proxies to (Docker: the deploy proxy routes /api instead).
const BACKEND = process.env["BACKEND_URL"] ?? "http://localhost:8000";

export default defineConfig({
  // Our own SSR entry (src/server.ts) wraps Start's handler with the branded error page.
  tanstackStart: {
    server: { entry: "server" },
  },
  vite: {
    server: {
      proxy: {
        // xfwd: the backend's same-site check compares Origin with X-Forwarded-Host,
        // and records the real client address.
        "/api": { target: BACKEND, changeOrigin: true, ws: false, xfwd: true },
        // /health is both a page and an API: a browser asking for HTML gets the app's page.
        "/health": {
          target: BACKEND,
          changeOrigin: true,
          bypass: (req) => {
            const accept = req.headers["accept"] ?? "";
            return accept.includes("text/html") ? req.url : undefined;
          },
        },
        "/uploads": { target: BACKEND, changeOrigin: true, xfwd: true },
      },
    },
  },
});
