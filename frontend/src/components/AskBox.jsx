import { useState } from "react";

import { askQuestion, documentFileUrl } from "../api.js";

const EXAMPLES = [
  "Is my washing machine motor covered?",
  "What expires this month?",
  "Where did I buy the TV?",
];

/**
 * Splits an answer into text and citation markers, so "[S1]" can be shown as a link.
 *
 * @param {string} answer e.g. "Covered for 10 years [S1]."
 * @returns {(string | {cite: string})[]} e.g. ["Covered for 10 years ", {cite: "S1"}, "."]
 */
export function splitCitations(answer) {
  return answer.split(/\[(S\d+)\]/).map((part, i) => (i % 2 === 1 ? { cite: part } : part));
}

/**
 * "Ask" box: a question about the user's purchases, answered from their own
 * documents (RAG). Each cited source links to the original file.
 */
export default function AskBox() {
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState(null);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState(null);

  /**
   * Sends a question and shows the answer.
   *
   * @param {string} text The question.
   */
  async function ask(text) {
    if (text.trim().length < 3) return;
    setAsking(true);
    setError(null);
    setResult(null);
    try {
      setResult(await askQuestion(text.trim()));
    } catch (err) {
      setError(err.message);
    } finally {
      setAsking(false);
    }
  }

  /** Form submit (Enter or the Ask button). @param {SubmitEvent} event */
  function handleSubmit(event) {
    event.preventDefault();
    ask(question);
  }

  /** An example chip: fill the box with it and ask straight away. @param {string} text */
  function askExample(text) {
    setQuestion(text);
    ask(text);
  }

  return (
    <section className="card ask" aria-label="Ask">
      <form onSubmit={handleSubmit} className="ask-form">
        <label htmlFor="ask-input" className="visually-hidden">Ask about your purchases</label>
        <input
          id="ask-input"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder={`Ask about your purchases, e.g. "${EXAMPLES[0]}"`}
          maxLength={500}
        />
        <button type="submit" className="primary" disabled={asking}>
          {asking ? "Thinking…" : "Ask"}
        </button>
      </form>

      {!result && !asking && !question && (
        <div className="examples" aria-label="Example questions">
          {EXAMPLES.map((text) => (
            <button key={text} type="button" className="chip" onClick={() => askExample(text)}>
              {text}
            </button>
          ))}
        </div>
      )}
      {asking && <p className="muted thinking" role="status">Looking through your bills…</p>}
      {error && <p role="alert" className="error">{error}</p>}

      {result && (
        <div className="answer" aria-live="polite">
          <p className={result.found ? "" : "muted"}>
            {splitCitations(result.answer).map((part, i) =>
              typeof part === "string" ? part : (
                <a key={i} href={`#source-${part.cite}`} className="cite">{part.cite}</a>
              ))}
          </p>
          {result.sources.length > 0 && (
            <ol className="sources" aria-label="Sources">
              {result.sources.map((s) => (
                <li key={s.id} id={`source-${s.id}`}>
                  <span className="cite">{s.id}</span>{" "}
                  <strong>{s.product_name ?? "Unknown product"}</strong>
                  {" · "}
                  {s.kind === "document" ? (
                    <a href={documentFileUrl(s.document_id)} target="_blank" rel="noreferrer">{s.filename}</a>
                  ) : (
                    "saved details"
                  )}
                  <p className="snippet">{s.snippet}</p>
                </li>
              ))}
            </ol>
          )}
        </div>
      )}
    </section>
  );
}
