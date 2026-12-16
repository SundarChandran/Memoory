// App settings, read in this order:
//   1. window.__MEMOORY_CONFIG__ from /config.js (production: written when the container starts)
//   2. VITE_* variables (local development, from .env)
//   3. defaults
// So one production image works in every environment without rebuilding.
const runtime = window.__MEMOORY_CONFIG__ ?? {};

export const config = {
  apiUrl: runtime.apiUrl || import.meta.env.VITE_API_URL || "http://localhost:8000",
  googleClientId: runtime.googleClientId || import.meta.env.VITE_GOOGLE_CLIENT_ID || "",
};
