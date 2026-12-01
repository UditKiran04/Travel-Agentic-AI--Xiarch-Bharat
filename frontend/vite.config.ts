import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      // Preserve the frontend host so backend origin checks also work on Vite's fallback ports.
      "/api": { target: "http://127.0.0.1:8000", changeOrigin: false },
    },
  },
});
