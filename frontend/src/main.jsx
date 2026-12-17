// Entry point: mounts the React app into <div id="root"> in index.html.
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { GoogleOAuthProvider } from "@react-oauth/google";

import App from "./App.jsx";
import { config } from "./config.js";
// Heading font, bundled with the app (no request to Google Fonts).
import "@fontsource-variable/bricolage-grotesque";
import "./styles.css";

// Public value (it is visible in the browser anyway), but it's configuration, not code.
const googleClientId = config.googleClientId;

createRoot(document.getElementById("root")).render(
  <StrictMode>
    {/* Loads Google's sign-in script once and shares the client id with the Google button. */}
    <GoogleOAuthProvider clientId={googleClientId}>
      <App />
    </GoogleOAuthProvider>
  </StrictMode>,
);
