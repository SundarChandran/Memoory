import { useEffect, useState } from "react";

import { getMe, logout } from "./api.js";
import Header from "./components/Header.jsx";
import LoginPage from "./components/LoginPage.jsx";
import ProductsPage from "./components/ProductsPage.jsx";

/**
 * Top-level component. Asks the backend who is logged in, then shows either
 * the login page or the products page.
 */
export default function App() {
  // undefined = still checking, null = logged out, object = logged-in user.
  const [user, setUser] = useState(undefined);
  const [error, setError] = useState(null);

  // On first load, the session cookie (if any) tells the backend who we are.
  useEffect(() => {
    getMe()
      .then(setUser)
      .catch((err) => {
        setError(`Cannot reach the server: ${err.message}`);
        setUser(null);
      });
  }, []);

  /** Logs out on the backend, then shows the login page. */
  async function handleLogout() {
    await logout();
    setUser(null);
  }

  if (user === undefined) return <p className="center muted">Loading…</p>;

  if (user === null) {
    return <LoginPage onLogin={setUser} initialError={error} />;
  }

  return (
    <>
      <Header user={user} onLogout={handleLogout} />
      <main className="container">
        <ProductsPage user={user} />
      </main>
    </>
  );
}
