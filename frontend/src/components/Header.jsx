import { useState } from "react";

import AiAccess from "./AiAccess.jsx";
import Logo from "./Logo.jsx";
import NotificationBell from "./NotificationBell.jsx";

/**
 * Top bar with the app name, "Connect AI", the notification bell, the user's name/photo
 * and a logout button.
 *
 * @param {{user: {email: string, name: string|null, avatar_url: string|null}, onLogout: () => void}} props
 */
export default function Header({ user, onLogout }) {
  const [aiOpen, setAiOpen] = useState(false);

  return (
    <header className="header">
      <span className="brand"><Logo size={30} /> Memoory</span>
      <div className="user">
        <button type="button" className="connect-ai" onClick={() => setAiOpen(true)}>
          Connect AI
        </button>
        <NotificationBell />
        {user.avatar_url && (
          // no-referrer: Google's photo URLs can refuse requests that carry a referrer.
          <img src={user.avatar_url} alt="" title={user.name ?? user.email} className="avatar"
            referrerPolicy="no-referrer" />
        )}
        <span className="user-name">{user.name ?? user.email}</span>
        <button type="button" onClick={onLogout}>Log out</button>
      </div>
      {aiOpen && <AiAccess onClose={() => setAiOpen(false)} />}
    </header>
  );
}
