import { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";

import { createToken, listTokens, mcpUrl, revokeToken } from "../api.js";
import { formatDate } from "../dates.js";

/**
 * Setup text for each AI tool, with the token filled in.
 *
 * @param {string} url MCP endpoint.
 * @param {string} token The new token (or a placeholder).
 * @returns {{name: string, text: string}[]}
 */
export function setupSnippets(url, token) {
  const desktop = {
    mcpServers: {
      memoory: {
        command: "npx",
        args: ["-y", "mcp-remote", url, "--header", "Authorization:${MEMOORY_AUTH}"],
        env: { MEMOORY_AUTH: `Bearer ${token}` },
      },
    },
  };
  return [
    { name: "Claude Code", text: `claude mcp add --transport http memoory ${url} \\\n  --header "Authorization: Bearer ${token}"` },
    { name: "Claude Desktop (claude_desktop_config.json)", text: JSON.stringify(desktop, null, 2) },
  ];
}

/**
 * Copies text to the clipboard, with "Copied" feedback on the button for 2 seconds.
 *
 * @param {{text: string, label?: string}} props
 */
function CopyButton({ text, label = "Copy" }) {
  const [copied, setCopied] = useState(false);

  /** Copy, then show "Copied" briefly. */
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);   // clipboard blocked: the text is still selectable on screen
    }
  }

  return <button type="button" className="chip" onClick={copy}>{copied ? "Copied" : label}</button>;
}

/**
 * "Connect AI" panel: create a personal access token and copy the setup for
 * Claude Code or Claude Desktop, so they can read your purchases over MCP.
 * Lists existing tokens with when they were last used, and revokes them.
 *
 * @param {{onClose: () => void}} props
 */
export default function AiAccess({ onClose }) {
  const [tokens, setTokens] = useState([]);
  const [name, setName] = useState("Claude Desktop");
  const [created, setCreated] = useState(null);   // the new token, shown once
  const [error, setError] = useState(null);
  const url = mcpUrl();

  /** Loads the token list. */
  const load = useCallback(async () => {
    try {
      setTokens(await listTokens());
    } catch (err) {
      setError(err.message);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // Escape closes the panel.
  useEffect(() => {
    const onKey = (e) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  /** Creates a token and shows it with the setup snippets. @param {SubmitEvent} event */
  async function handleCreate(event) {
    event.preventDefault();
    setError(null);
    try {
      setCreated(await createToken(name.trim() || "AI assistant"));
      await load();
    } catch (err) {
      setError(err.message);
    }
  }

  /** Revokes a token. @param {{id: string, name: string}} token */
  async function handleRevoke(token) {
    setError(null);
    try {
      await revokeToken(token.id);
      if (created?.id === token.id) setCreated(null);
      await load();
    } catch (err) {
      setError(err.message);
    }
  }

  // Rendered into <body>: the sticky header's backdrop blur would otherwise
  // become the panel's frame and clip it to the header's 60px.
  return createPortal(
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <section className="card ai-panel" role="dialog" aria-modal="true" aria-labelledby="ai-title">
        <div className="ai-head">
          <h2 id="ai-title">Connect an AI assistant</h2>
          <button type="button" className="icon" aria-label="Close" onClick={onClose}>✕</button>
        </div>
        <p className="muted">
          Let Claude (or any MCP app) look up your purchases, covers and reminders, and answer
          questions from your bills. It can only read; it can't change anything.
        </p>

        {created ? (
          <div className="new-token" role="status">
            <p><strong>Your token for {created.name}.</strong> Copy it now: it won&apos;t be shown again.</p>
            <div className="token-row">
              <code>{created.token}</code>
              <CopyButton text={created.token} />
            </div>
            {setupSnippets(url, created.token).map((s) => (
              <div key={s.name} className="snippet-block">
                <div className="snippet-head"><span>{s.name}</span><CopyButton text={s.text} /></div>
                <pre>{s.text}</pre>
              </div>
            ))}
            <button type="button" onClick={() => setCreated(null)}>Done</button>
          </div>
        ) : (
          <form className="token-form" onSubmit={handleCreate}>
            <label htmlFor="token-name">Name it after the app you&apos;ll use</label>
            <div className="token-row">
              <input id="token-name" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />
              <button type="submit" className="primary">Create token</button>
            </div>
            <p className="muted small">Server address: <code>{url}</code></p>
          </form>
        )}

        {error && <p role="alert" className="error">{error}</p>}

        {tokens.length > 0 && (
          <>
            <h3>Your tokens</h3>
            <ul className="token-list">
              {tokens.map((t) => (
                <li key={t.id}>
                  <span>
                    <strong>{t.name}</strong> <code>{t.prefix}…</code>
                    <span className="muted small">
                      {" "}· {t.last_used_at ? `last used ${formatDate(t.last_used_at.slice(0, 10))}` : "never used"}
                    </span>
                  </span>
                  <button type="button" onClick={() => handleRevoke(t)}>Revoke</button>
                </li>
              ))}
            </ul>
          </>
        )}
      </section>
    </div>,
    document.body,
  );
}
