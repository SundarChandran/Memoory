import { useCallback, useEffect, useRef, useState } from "react";

import {
  dismissNotification, listNotifications, markAllNotificationsRead, markNotificationRead,
} from "../api.js";
import { formatDate } from "../dates.js";

const REFRESH_MS = 5 * 60 * 1000;   // the worker runs daily; a 5-minute refresh is plenty

/** Bell icon, drawn inline. */
function BellIcon() {
  return (
    <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" fill="none"
      stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M18 8a6 6 0 1 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
      <path d="M13.7 21a2 2 0 0 1-3.4 0" />
    </svg>
  );
}

/**
 * The bell in the header: unread count, and a panel listing notifications
 * (e.g. "Car insurance for Swift VXi ends on 24 Dec 2026") with read / dismiss.
 */
export default function NotificationBell() {
  const [items, setItems] = useState([]);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState(null);
  const panelRef = useRef(null);

  /** Loads the list from the backend. */
  const load = useCallback(async () => {
    try {
      setItems(await listNotifications());
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, []);

  // Load now and every few minutes.
  useEffect(() => {
    load();
    const timer = setInterval(load, REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  // Close the panel on Escape or a click outside it.
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => e.key === "Escape" && setOpen(false);
    const onClick = (e) => panelRef.current && !panelRef.current.contains(e.target) && setOpen(false);
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onClick);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onClick);
    };
  }, [open]);

  /**
   * Runs an action, then reloads the list.
   *
   * @param {() => Promise<unknown>} action
   */
  async function act(action) {
    try {
      await action();
    } catch (err) {
      setError(err.message);
    }
    await load();
  }

  const unread = items.filter((n) => !n.is_read).length;
  return (
    <div className="bell" ref={panelRef}>
      <button
        type="button"
        className="bell-button"
        aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <BellIcon />
        {unread > 0 && <span className="bell-count" aria-hidden="true">{unread}</span>}
      </button>

      {open && (
        <div className="bell-panel" role="dialog" aria-label="Notifications">
          <div className="bell-head">
            <strong>Notifications</strong>
            {unread > 0 && (
              <button type="button" className="link" onClick={() => act(markAllNotificationsRead)}>
                Mark all read
              </button>
            )}
          </div>
          {error && <p role="alert" className="error">{error}</p>}
          {items.length === 0 ? (
            <p className="muted">Nothing to remind you about.</p>
          ) : (
            <ul>
              {items.map((n) => (
                <li key={n.id} className={n.is_read ? "read" : "unread"}>
                  <button type="button" className="bell-item"
                    onClick={() => !n.is_read && act(() => markNotificationRead(n.id))}>
                    <span>{n.message}</span>
                    <span className="muted">Due {formatDate(n.due_date)}</span>
                  </button>
                  <button type="button" className="icon" aria-label={`Dismiss: ${n.message}`}
                    onClick={() => act(() => dismissNotification(n.id))}>×</button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
