import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In dev, /api is forwarded to FastAPI so no CORS or URL config is needed.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": "http://localhost:8000" } },
});
