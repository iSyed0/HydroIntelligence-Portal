// Vite settings for the HydroAI dashboard.
// During development, requests to /api, /health and the API docs (/docs) are forwarded ("proxied") to the
// FastAPI backend on port 8000, so the browser only ever talks to one address.
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const API = process.env.VITE_API_TARGET || "http://localhost:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // The chart (Plotly) and map (Mapbox GL) libraries are ~1 MB each; they load only on
  // the pages that need them, so the default 500 kB warning is raised.
  build: { chunkSizeWarningLimit: 1300 },
  server: {
    port: 5173,
    proxy: { "/api": API, "/health": API, "/docs": API, "/openapi.json": API },
  },
});
