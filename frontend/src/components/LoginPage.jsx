import { useState } from "react";
import { GoogleLogin } from "@react-oauth/google";

import { loginWithGoogle } from "../api.js";
import { config } from "../config.js";

/**
 * Sign-in screen with Google's official button.
 *
 * Flow: Google gives the browser an ID token -> we POST it to /auth/google ->
 * the backend verifies it and sets our session cookie -> we get the user back.
 *
 * @param {{onLogin: (user: object) => void, initialError?: string|null}} props
 */
export default function LoginPage({ onLogin, initialError = null }) {
  const [error, setError] = useState(initialError);

  /**
   * Called by the Google button after the user picks an account.
   *
   * @param {{credential?: string}} response Google's response; `credential` is the ID token.
   */
  async function handleSuccess(response) {
    try {
      setError(null);
      onLogin(await loginWithGoogle(response.credential));
    } catch (err) {
      setError(`Login failed: ${err.message}`);
    }
  }

  return (
    <main className="login">
      <h1 className="brand">Memoory</h1>
      <p className="tagline">Your purchases, always remembered.</p>
      {config.googleClientId ? (
        <GoogleLogin
          onSuccess={handleSuccess}
          onError={() => setError("Google sign-in was cancelled or failed.")}
        />
      ) : (
        // Without a client id, Google's button fails silently; say why instead.
        <p className="error">GOOGLE_CLIENT_ID is not set in .env, so Google sign-in is off.</p>
      )}
      {error && <p role="alert" className="error">{error}</p>}
    </main>
  );
}
