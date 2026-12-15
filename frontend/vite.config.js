import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Vite builds and serves the React app. Docs: https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // In Docker on Windows/macOS, file-change events don't always reach the
    // container, so compose sets WATCH_POLLING=true to poll for changes instead.
    watch: { usePolling: process.env.WATCH_POLLING === "true" },
  },
  test: {
    environment: "jsdom",
    setupFiles: "./src/test/setup.js",
    // Dummy id so the (mocked) Google button renders in tests.
    env: { VITE_GOOGLE_CLIENT_ID: "test-client-id.apps.googleusercontent.com" },
  },
});
